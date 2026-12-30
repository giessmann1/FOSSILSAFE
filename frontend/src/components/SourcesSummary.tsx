import React, { useCallback, useEffect, useRef, useState } from "react"
import { api, PlanSummary } from "@/lib/api"
import { cn } from "@/lib/utils"
import TapeStockEditor from "@/components/TapeStockEditor"

function formatBytes(n?: number): string {
    if (!n) return '0 B'
    const units = ['B', 'KB', 'MB', 'GB', 'TB']
    let v = n
    let i = 0
    while (v >= 1000 && i < units.length - 1) { v /= 1000; i++ }
    return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`
}

/** Totals across all sources and a "Check all sources" button. */
export default function SourcesSummary({ onChecked }: { onChecked?: () => void }) {
    const [summary, setSummary] = useState<PlanSummary | null>(null)
    const [message, setMessage] = useState('')
    const timer = useRef<number | null>(null)
    const wasRunning = useRef(false)

    const load = useCallback(async () => {
        const res = await api.getPlanSummary()
        if (res.success && res.data) setSummary(res.data)
    }, [])

    useEffect(() => { queueMicrotask(() => { void load() }) }, [load])

    useEffect(() => {
        const running = (summary?.totals.running || 0) > 0
        if (running) {
            timer.current = window.setTimeout(() => void load(), 5000)
        } else if (wasRunning.current) {
            onChecked?.()
        }
        wasRunning.current = running
        return () => { if (timer.current) window.clearTimeout(timer.current) }
    }, [summary, load, onChecked])

    const checkAll = async () => {
        setMessage('')
        const res = await api.checkAllSources()
        if (res.success) {
            setMessage(`Checking ${res.data?.started.length || 0} source(s)…`)
            void load()
            onChecked?.()
        } else {
            setMessage(res.error || 'Could not start the checks')
        }
    }

    const t = summary?.totals
    const running = (t?.running || 0) > 0
    return (
        <div className="bg-[#121214] border border-[#27272a] rounded p-4 space-y-3">
            <div className="flex items-center justify-between gap-4 flex-wrap">
                <div>
                    <h4 className="text-[10px] font-bold text-white uppercase tracking-[0.2em]">Across all sources</h4>
                    <p className="text-[10px] text-[#71717a] mt-0.5">
                        {t?.oldest_check ? `Based on checks since ${new Date(t.oldest_check).toLocaleString()}` : 'Not checked yet'}
                        {t && t.checked < t.sources && ` · ${t.sources - t.checked} source(s) without a result`}
                    </p>
                </div>
                <button
                    type="button"
                    onClick={() => void checkAll()}
                    disabled={running}
                    className="px-3 py-2 rounded border border-primary/30 bg-primary/10 text-primary text-[10px] font-bold uppercase tracking-wider disabled:opacity-50"
                >
                    {running ? `Checking… (${t?.running} running)` : 'Check all sources'}
                </button>
            </div>

            {t && (
                <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
                    <Stat label="Data to write" value={formatBytes(t.bytes_to_write)} />
                    <Stat label="New tapes needed" value={String(t.new_tapes_needed)} highlight={t.new_tapes_needed > 0} />
                    <Stat label="Registered, unused" value={String(t.unused_tapes_on_hand)}
                        sub={summary?.unused_tapes.length ? summary.unused_tapes.slice(0, 4).join(', ') + (summary.unused_tapes.length > 4 ? ', …' : '') : 'empty tapes FossilSafe knows'} />
                    <Stat label="Blank in stock" value={String(t.blank_tapes_in_stock ?? 0)}
                        sub="not registered yet"
                        action={<TapeStockEditor compact value={t.blank_tapes_in_stock ?? 0} onSaved={() => void load()} />} />
                    <Stat label="Tapes to order" value={String(t.tapes_to_order)} highlight={t.tapes_to_order > 0} />
                </div>
            )}

            {summary && summary.sources.some(s => s.new_tapes_needed > 0) && (
                <div className="text-[10px] text-[#a1a1aa] space-y-0.5">
                    {summary.sources.filter(s => s.new_tapes_needed > 0).map(s => (
                        <div key={s.source_id}>
                            <span className="font-bold text-white">{s.name}</span>: {formatBytes(s.bytes_to_write)}, {s.new_tapes_needed} new tape{s.new_tapes_needed === 1 ? '' : 's'}
                            {s.continues_on ? ` (after filling ${s.continues_on})` : ''}
                        </div>
                    ))}
                </div>
            )}
            {message && <div className="text-[10px] text-[#a1a1aa]">{message}</div>}
        </div>
    )
}

function Stat({ label, value, sub, highlight, action }: { label: string; value: string; sub?: string; highlight?: boolean; action?: React.ReactNode }) {
    return (
        <div className="rounded border border-[#27272a] bg-[#18181b]/50 p-3">
            <div className="flex items-center justify-between gap-2">
                <div className="text-[9px] text-[#a1a1aa] uppercase font-bold tracking-widest">{label}</div>
                {action}
            </div>
            <div className={cn("text-lg font-bold font-mono", highlight ? "text-primary" : "text-white")}>{value}</div>
            {sub && <div className="text-[9px] text-[#71717a] font-mono truncate" title={sub}>{sub}</div>}
        </div>
    )
}
