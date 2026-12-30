import { useCallback, useEffect, useState } from "react"
import { api } from "@/lib/api"

type Inserted = Awaited<ReturnType<typeof api.getInsertedTape>>['data']

// Last known drive state, shared across pages so the banner shows instantly
// when switching pages and refreshes in the background.
let lastKnown: Inserted | null = null

/**
 * Standalone drive: shows what is inserted and lets the operator register an
 * unassigned tape under the next name of the naming scheme (optionally format it).
 */
export default function DriveStatusBanner({ onRegistered }: { onRegistered?: (name: string) => void }) {
    const [info, setInfo] = useState<Inserted | null>(lastKnown)
    const [busy, setBusy] = useState(false)
    const [message, setMessage] = useState('')

    const load = useCallback(async (fresh = false) => {
        const res = await api.getInsertedTape(fresh)
        if (res.success && res.data) {
            lastKnown = res.data
            setInfo(res.data)
        }
    }, [])

    useEffect(() => {
        // Page switch: answer from the server cache (fast); polling asks the drive.
        queueMicrotask(() => { void load(false) })
        const t = window.setInterval(() => void load(true), 15000)
        return () => window.clearInterval(t)
    }, [load])

    if (!info || info.state === 'unsupported') return null

    const register = async (format: boolean) => {
        setBusy(true)
        setMessage('')
        try {
            const res = await api.registerNewTape(info.suggested_name || undefined)
            if (!res.success || !res.data) throw new Error(res.error || 'Could not register the tape')
            const name = res.data.barcode
            if (format) {
                const f = await api.formatTape(name, 0)
                setMessage(f.success
                    ? `Registered as ${name}; formatting started (see Jobs). Label the tape ${name}.`
                    : `Registered as ${name}, but formatting failed to start: ${f.error || 'unknown error'}`)
            } else {
                setMessage(`Registered as ${name}. Label the tape ${name}.`)
            }
            onRegistered?.(name)
            void load(true)
        } catch (e: unknown) {
            setMessage(e instanceof Error ? e.message : 'Registration failed')
        } finally {
            setBusy(false)
        }
    }

    const ejectTape = async () => {
        setBusy(true)
        setMessage('')
        const res = await api.ejectDriveTape()
        setBusy(false)
        setMessage(res.success ? 'Tape ejected. Take it out of the drive.' : (res.error || 'Could not eject the tape'))
        void load(true)
    }

    const ejectButton = (
        <button type="button" disabled={busy} onClick={() => void ejectTape()}
            className="h-7 px-2 rounded border border-[#3f3f46] text-[10px] font-bold uppercase text-[#e4e4e7] hover:text-white disabled:opacity-50">
            Eject
        </button>
    )

    const loadTape = async () => {
        setBusy(true)
        setMessage('')
        const res = await api.loadInsertedTape()
        setBusy(false)
        if (!res.success) setMessage(res.error || 'No cartridge could be loaded')
        void load(true)
    }

    const box = "rounded border p-3 flex items-center justify-between gap-3 flex-wrap text-[11px]"
    if (info.state === 'unassigned') {
        return (
            <div className={`${box} border-amber-500/40 bg-amber-500/10`}>
                <div className="text-amber-200">
                    <span className="font-bold">Unassigned tape in the drive</span>
                    {info.serial && <span className="text-amber-200/70"> (serial {info.serial})</span>}
                    {info.suggested_name && <> — next name: <span className="font-mono font-bold">{info.suggested_name}</span></>}
                    {message && <div className="text-[10px] text-[#e4e4e7] mt-1">{message}</div>}
                </div>
                <div className="flex gap-2">
                    {ejectButton}
                    <button type="button" disabled={busy} onClick={() => void register(false)}
                        className="h-8 px-3 rounded border border-amber-400/40 text-amber-200 text-[10px] font-bold uppercase disabled:opacity-50">
                        Register as {info.suggested_name}
                    </button>
                    <button type="button" disabled={busy} onClick={() => void register(true)}
                        className="h-8 px-3 rounded bg-amber-400 text-black text-[10px] font-bold uppercase disabled:opacity-50">
                        Register &amp; format (erases tape)
                    </button>
                </div>
            </div>
        )
    }
    return (
        <div className={`${box} border-[#27272a] bg-[#121214] text-[#a1a1aa]`}>
            <div>
                Drive:{' '}
                {(info.state === 'empty' || info.state === 'not_loaded') && (
                    <>
                        no tape loaded
                        <span className="text-[#71717a]"> (empty, or a cartridge sits unloaded in the drive)</span>
                        <button type="button" disabled={busy} onClick={() => void loadTape()}
                            className="ml-3 h-7 px-2 rounded border border-[#3f3f46] text-[10px] font-bold uppercase text-[#e4e4e7] hover:text-white disabled:opacity-50">
                            {busy ? 'Loading…' : 'Load tape'}
                        </button>
                    </>
                )}
                {info.state === 'busy' && <>in use{info.name ? <> (<span className="font-mono text-white">{info.name}</span>)</> : ''}</>}
                {info.state === 'registered' && (
                    <>
                        <span className="font-mono text-white font-bold">{info.name}</span>
                        {info.ltfs_formatted === false && <span className="text-amber-300"> · not formatted yet</span>}
                        {!info.loaded && <span> · unloaded</span>}
                        <span className="ml-3">{ejectButton}</span>
                    </>
                )}
                {message && <div className="text-[10px] mt-1">{message}</div>}
            </div>
        </div>
    )
}
