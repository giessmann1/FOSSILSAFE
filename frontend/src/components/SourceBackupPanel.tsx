import { useCallback, useEffect, useRef, useState } from "react"
import { api, SourceItem, SourcePlan } from "@/lib/api"
import { cn } from "@/lib/utils"

type Mode = 'full' | 'incremental'

function formatBytes(n?: number): string {
    if (!n) return '0 B'
    const units = ['B', 'KB', 'MB', 'GB', 'TB']
    let v = n
    let i = 0
    while (v >= 1000 && i < units.length - 1) {
        v /= 1000
        i++
    }
    return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`
}

function formatDuration(seconds?: number): string {
    if (!seconds) return ''
    if (seconds < 90) return `${Math.round(seconds)} s`
    const m = Math.round(seconds / 60)
    return m < 90 ? `${m} min` : `${(m / 60).toFixed(1)} h`
}

/**
 * Per-source backup controls: default backup mode, "Check for changes"
 * (background plan: data to write and tapes needed) and "Back up now".
 */
export default function SourceBackupPanel({ source, onJobCreated }: { source: SourceItem; onJobCreated?: (jobId: number) => void }) {
    const sourceId = String(source.id)
    const sourceType = String(source.source_type || source.type || '').toLowerCase()
    const plannable = sourceType === 'local'
    const [mode, setMode] = useState<Mode>(source.backup_mode || 'incremental')
    const [intervalDays, setIntervalDays] = useState<number>(source.plan_interval_days || 0)
    const [nextCheck, setNextCheck] = useState<string | null>(null)
    const [plan, setPlan] = useState<SourcePlan | null>(null)
    const [busy, setBusy] = useState(false)
    const [message, setMessage] = useState('')
    const timer = useRef<number | null>(null)

    const load = useCallback(async () => {
        const res = await api.getSourcePlan(sourceId)
        if (res.success && res.data) {
            setPlan(res.data.plan)
            if (res.data.backup_mode) setMode(res.data.backup_mode)
            setIntervalDays(res.data.plan_interval_days || 0)
            setNextCheck(res.data.next_check_at || null)
        }
    }, [sourceId])

    useEffect(() => {
        if (plannable) void load()
    }, [load, plannable])

    useEffect(() => {
        if (plan?.status === 'running') {
            timer.current = window.setTimeout(() => void load(), 5000)
        }
        return () => {
            if (timer.current) window.clearTimeout(timer.current)
        }
    }, [plan, load])

    const changeMode = async (next: Mode) => {
        setMode(next)
        const res = await api.updateSourceSettings(sourceId, { backup_mode: next })
        if (!res.success) setMessage(res.error || 'Could not save backup mode')
    }

    const changeInterval = async (days: number) => {
        setIntervalDays(days)
        const res = await api.updateSourceSettings(sourceId, { plan_interval_days: days })
        if (res.success && res.data) setNextCheck(res.data.next_check_at || null)
        else setMessage(res.error || 'Could not save automatic check')
    }

    const check = async () => {
        setMessage('')
        const res = await api.startSourcePlan(sourceId, { mode })
        if (res.success && res.data) setPlan(res.data.plan)
        else setMessage(res.error || 'Could not start the check')
    }

    const backupNow = async () => {
        if (!plan?.tape_names?.length) return
        setBusy(true)
        setMessage('')
        try {
            // Re-read the plan so tape names are allocated now, not when the check ran.
            const fresh = await api.getSourcePlan(sourceId)
            const tapes = fresh.success && fresh.data?.plan?.tape_names?.length ? fresh.data.plan.tape_names : plan.tape_names
            const job = {
                job_type: 'backup',
                name: `${source.name}-${mode}-${new Date().toISOString().slice(0, 10)}`,
                source_id: sourceId,
                tapes,
                backup_mode: mode,
                compression: 'none',
                encryption: 'none' as const,
            }
            const pre = await api.runPreflight(job)
            const result = pre.data?.result as { valid?: boolean; passed?: boolean; errors?: string[] } | undefined
            if (!pre.success || !result || result.valid === false || result.passed === false) {
                const errs = result?.errors?.join('; ')
                throw new Error(errs || pre.error || 'Preflight check failed')
            }
            const res = await api.createJob({ ...job, preflight_passed: true })
            if (!res.success || !res.data) throw new Error(res.error || 'Could not create the backup job')
            setMessage(`Backup job #${res.data.job_id} started with ${tapes.join(', ')}. Label new tapes with these names and insert ${tapes[0]} when asked.`)
            onJobCreated?.(res.data.job_id)
        } catch (e: unknown) {
            setMessage(e instanceof Error ? e.message : 'Backup failed to start')
        } finally {
            setBusy(false)
        }
    }

    if (!plannable) {
        return <span className="text-[10px] text-[#71717a]">Planning: local sources only</span>
    }

    const running = plan?.status === 'running'
    const spareTapes = plan?.spare_tapes ?? []
    const freshTapes = (plan?.new_tapes ?? []).filter(t => !spareTapes.includes(t))

    return (
        <div className="space-y-2 min-w-[260px]">
            <div className="flex items-center gap-2">
                <select
                    aria-label={`Backup mode for ${source.name}`}
                    value={mode}
                    onChange={(e) => void changeMode(e.target.value as Mode)}
                    className="h-7 rounded border border-[#27272a] bg-[#18181b] px-2 text-[10px] font-bold uppercase text-white"
                >
                    <option value="incremental">Incremental</option>
                    <option value="full">Full</option>
                </select>
                <button
                    type="button"
                    onClick={() => void check()}
                    disabled={running}
                    className="h-7 px-2 rounded border border-primary/30 bg-primary/10 text-primary text-[10px] font-bold uppercase disabled:opacity-50"
                >
                    {running ? 'Checking…' : 'Check for changes'}
                </button>
            </div>

            <div className="flex items-center gap-2 text-[10px] text-[#a1a1aa]">
                <span>Auto-check</span>
                <select
                    aria-label={`Automatic change check for ${source.name}`}
                    value={intervalDays}
                    onChange={(e) => void changeInterval(Number(e.target.value))}
                    className="h-6 rounded border border-[#27272a] bg-[#18181b] px-1 text-[10px] text-white"
                >
                    <option value={0}>Off</option>
                    <option value={1}>Daily</option>
                    <option value={7}>Weekly</option>
                    <option value={14}>Every 2 weeks</option>
                    <option value={30}>Monthly</option>
                    {![0, 1, 7, 14, 30].includes(intervalDays) && <option value={intervalDays}>Every {intervalDays} days</option>}
                </select>
                {intervalDays > 0 && nextCheck && !running && (
                    <span className="text-[#71717a]">next {new Date(nextCheck) <= new Date() ? 'soon' : new Date(nextCheck).toLocaleDateString()}</span>
                )}
            </div>

            {running && (
                <div className="text-[10px] text-[#a1a1aa]">
                    Scanning… {(plan?.files_scanned || 0).toLocaleString()} files so far
                </div>
            )}
            {plan?.status === 'failed' && (
                <div className="text-[10px] text-red-400">Check failed: {plan.error}</div>
            )}
            {plan?.status === 'interrupted' && (
                <div className="text-[10px] text-amber-400">Last check was interrupted. Run it again.</div>
            )}
            {plan?.status === 'completed' && (
                <div className="text-[10px] text-[#e4e4e7] space-y-1">
                    <div>
                        <span className="font-bold">{(plan.files_to_write || 0).toLocaleString()}</span> files,{' '}
                        <span className="font-bold">{formatBytes(plan.bytes_to_write)}</span> to write
                        {plan.mode === 'incremental' && <> ({(plan.files_unchanged || 0).toLocaleString()} unchanged)</>}
                    </div>
                    {!!plan.files_missing_on_tape && (
                        <div className="text-amber-300">
                            incl. {plan.files_missing_on_tape.toLocaleString()} unchanged file(s) whose tape was deleted
                        </div>
                    )}
                    {typeof plan.new_tape_fill_ratio === 'number' && (
                        <div className="space-y-0.5">
                            <div className={cn("font-bold", plan.fills_new_tape ? "text-primary" : "text-[#a1a1aa]")}>
                                {plan.fills_new_tape
                                    ? `Ready: ${plan.new_tape_fill_ratio.toFixed(1)} tapes' worth of new data`
                                    : `${Math.round(plan.new_tape_fill_ratio * 100)}% of a new tape`}
                            </div>
                            <div className="h-1.5 w-full rounded bg-[#27272a] overflow-hidden">
                                <div
                                    className={cn("h-full", plan.fills_new_tape ? "bg-primary" : "bg-amber-400")}
                                    style={{ width: `${Math.round(Math.min(1, plan.new_tape_fill_ratio) * 100)}%` }}
                                />
                            </div>
                        </div>
                    )}
                    {plan.tapes_needed ? (
                        <div>
                            {plan.start_tape && (
                                <>continues on <span className="font-mono text-primary">{plan.start_tape}</span>{(plan.new_tapes?.length || 0) > 0 ? ' + ' : ''}</>
                            )}
                            {spareTapes.length > 0 && (
                                <span>uses blank registered tape{spareTapes.length === 1 ? '' : 's'}{' '}
                                    <span className="font-mono text-primary">{spareTapes.join(', ')}</span>
                                    {freshTapes.length > 0 ? ' + ' : ''}
                                </span>
                            )}
                            {freshTapes.length > 0 && (
                                <span>needs {freshTapes.length} new tape{freshTapes.length === 1 ? '' : 's'}</span>
                            )}
                            {freshTapes.length > 0 && (
                                <div className="text-[#71717a]">
                                    Names are assigned when you start the backup (next free: <span className="font-mono">{freshTapes[0]}</span>)
                                </div>
                            )}
                        </div>
                    ) : (
                        <div className="text-primary">Nothing new to back up</div>
                    )}
                    {!!plan.files_split_into_parts && (
                        <div className="text-[#a1a1aa]">{plan.files_split_into_parts} file(s) larger than one tape will be written in parts across tapes</div>
                    )}
                    {!!plan.files_too_large_for_a_tape && (
                        <div className="text-amber-400">{plan.files_too_large_for_a_tape} file(s) larger than one tape will be skipped</div>
                    )}
                    <div className="text-[#71717a]">
                        {plan.trigger === 'scheduled' ? 'Auto-checked' : 'Checked'} {plan.finished_at ? new Date(plan.finished_at).toLocaleString() : ''}
                        {plan.duration_seconds ? ` in ${formatDuration(plan.duration_seconds)}` : ''}
                    </div>
                    {!!plan.tapes_needed && (
                        <button
                            type="button"
                            onClick={() => void backupNow()}
                            disabled={busy}
                            className="h-7 px-2 rounded bg-primary text-black text-[10px] font-bold uppercase disabled:opacity-50"
                        >
                            {busy ? 'Starting…' : 'Back up now'}
                        </button>
                    )}
                </div>
            )}
            {message && <div className="text-[10px] text-[#a1a1aa]">{message}</div>}
        </div>
    )
}
