import { useCallback, useEffect, useState } from "react"
import { api, DeletedTape, TapeNaming } from "@/lib/api"
import TapeStockEditor from "@/components/TapeStockEditor"

const GENERATION_LABELS: Record<string, string> = {
    L5: 'LTO-5 (1.5 TB)',
    L6: 'LTO-6 (2.5 TB)',
    L7: 'LTO-7 (6 TB)',
    L8: 'LTO-8 (12 TB)',
    L9: 'LTO-9 (18 TB)',
}

/** Settings -> Tape Naming: scheme for names suggested for new tapes. */
export default function TapeNamingSettings() {
    const [form, setForm] = useState<TapeNaming | null>(null)
    const [saved, setSaved] = useState<TapeNaming | null>(null)
    const [preview, setPreview] = useState<string[]>([])
    const [message, setMessage] = useState('')
    const [error, setError] = useState('')
    const [reserved, setReserved] = useState<DeletedTape[]>([])
    const [stock, setStock] = useState(0)

    const load = useCallback(async () => {
        const res = await api.getTapeNaming()
        if (res.success && res.data) {
            setForm(res.data.naming)
            setSaved(res.data.naming)
            setPreview(res.data.preview || [])
        }
        const r = await api.getReservedTapeNames()
        if (r.success && r.data) setReserved(r.data.reserved)
        const st = await api.getTapeStock()
        if (st.success && st.data) setStock(st.data.blank_tapes_in_stock)
    }, [])

    useEffect(() => { queueMicrotask(() => { void load() }) }, [load])

    useEffect(() => {
        if (!form) return
        const t = window.setTimeout(async () => {
            const res = await api.previewTapeNaming(form)
            if (res.success && res.data) {
                setPreview(res.data.preview || [])
                setError('')
            } else {
                setPreview([])
                setError(res.error || 'Invalid naming scheme')
            }
        }, 300)
        return () => window.clearTimeout(t)
    }, [form])

    if (!form) return <div className="text-[#a1a1aa] text-xs">Loading…</div>

    const update = (patch: Partial<TapeNaming>) => {
        setMessage('')
        setForm({ ...form, ...patch })
    }

    const save = async () => {
        const res = await api.updateTapeNaming(form)
        if (res.success && res.data) {
            setSaved(res.data.naming)
            setForm(res.data.naming)
            setPreview(res.data.preview || [])
            setMessage('Saved. New tapes will be named with this scheme; existing tapes keep their names.')
        } else {
            setError(res.error || 'Could not save')
        }
    }

    const dirty = JSON.stringify(form) !== JSON.stringify(saved)
    const length = form.prefix.length + Number(form.digits) + form.suffix.length
    const input = "h-9 w-full rounded border border-[#27272a] bg-[#18181b] px-3 text-xs text-white font-mono uppercase outline-none focus:border-primary"
    const label = "block text-[9px] font-bold uppercase tracking-widest text-[#a1a1aa] mb-1"

    return (
        <div className="space-y-6 max-w-2xl">
            <div>
                <h3 className="text-xs font-bold text-white uppercase tracking-[0.25em]">Tape Naming</h3>
                <p className="text-[10px] text-[#a1a1aa] mt-1 font-bold uppercase tracking-wider">
                    Scheme for the names FossilSafe suggests for new tapes. Existing tapes keep their names.
                </p>
            </div>

            <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                <div>
                    <label className={label} htmlFor="tn-prefix">Prefix</label>
                    <input id="tn-prefix" className={input} value={form.prefix}
                        onChange={e => update({ prefix: e.target.value.toUpperCase() })} />
                </div>
                <div>
                    <label className={label} htmlFor="tn-digits">Digits</label>
                    <input id="tn-digits" className={input} type="number" min={1} max={8} value={form.digits}
                        onChange={e => update({ digits: Number(e.target.value) })} />
                </div>
                <div>
                    <label className={label} htmlFor="tn-start">Start number</label>
                    <input id="tn-start" className={input} type="number" min={0} value={form.start}
                        onChange={e => update({ start: Number(e.target.value) })} />
                </div>
                <div>
                    <label className={label} htmlFor="tn-suffix">Suffix</label>
                    <input id="tn-suffix" className={input} value={form.suffix}
                        onChange={e => update({ suffix: e.target.value.toUpperCase() })} />
                </div>
            </div>

            <div className="max-w-xs">
                <label className={label} htmlFor="tn-gen">Tape generation of new tapes</label>
                <select id="tn-gen" className={input} value={form.generation}
                    onChange={e => update({ generation: e.target.value })}>
                    {Object.entries(GENERATION_LABELS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select>
                <p className="text-[10px] text-[#71717a] mt-1">Used for capacity planning and part sizes.</p>
            </div>

            <div className="rounded border border-[#27272a] bg-[#121214] p-4 space-y-1">
                <div className={label}>Next names</div>
                {preview.length > 0 ? (
                    <div className="font-mono text-sm text-primary">{preview.join(', ')}, …</div>
                ) : (
                    <div className="text-[10px] text-red-400">{error || 'No preview'}</div>
                )}
                {!error && (10 ** Number(form.digits)) - Number(form.start) < 100 && (
                    <div className="text-[10px] text-amber-300">
                        This scheme allows only {(10 ** Number(form.digits)) - Number(form.start)} names. Use more digits for a larger collection.
                    </div>
                )}
                {length !== 8 && !error && (
                    <div className="text-[10px] text-amber-300">
                        Names are {length} characters long. Standard LTO barcode labels have 8 characters
                        (6 + generation code, e.g. FS0001L5); other lengths are fine for hand-written labels.
                    </div>
                )}
                {form.suffix && form.suffix !== form.generation && !error && (
                    <div className="text-[10px] text-amber-300">
                        The suffix {form.suffix} differs from the generation code {form.generation}.
                    </div>
                )}
            </div>

            <div className="rounded border border-[#27272a] bg-[#121214] p-4 space-y-2">
                <div className={label}>Blank tapes in stock (not registered yet)</div>
                <div className="flex items-center gap-3">
                    <span className="font-mono text-lg text-white">{stock}</span>
                    <TapeStockEditor value={stock} onSaved={setStock} />
                </div>
                <p className="text-[10px] text-[#71717a]">
                    Counted in "Tapes to order" on the Sources page. Goes down by one each time a new tape is registered.
                </p>
            </div>

            {reserved.length > 0 && (
                <div className="rounded border border-[#27272a] bg-[#121214] p-4 space-y-2">
                    <div className={label}>Reserved names of deleted tapes</div>
                    <p className="text-[10px] text-[#71717a]">
                        These names are never suggested again because their labels may still exist.
                        Release a name to forget the tape completely and allow the name again.
                    </p>
                    {reserved.map(r => (
                        <div key={r.barcode} className="flex items-center justify-between text-[11px]">
                            <span className="font-mono text-white">{r.barcode}</span>
                            <button type="button"
                                onClick={async () => {
                                    if (!window.confirm(`Release ${r.barcode}? It may then be given to a new tape; remove or relabel the old label.`)) return
                                    const res = await api.releaseReservedTapeName(r.barcode)
                                    if (res.success) void load()
                                }}
                                className="h-6 px-2 rounded border border-[#3f3f46] text-[10px] font-bold uppercase text-[#a1a1aa] hover:text-white">
                                Release
                            </button>
                        </div>
                    ))}
                </div>
            )}

            <div className="flex items-center gap-3">
                <button type="button" onClick={() => void save()} disabled={!dirty || !!error}
                    className="px-4 py-2 bg-primary text-black font-bold rounded text-[10px] uppercase tracking-[0.2em] disabled:opacity-40">
                    Save
                </button>
                {message && <span className="text-[10px] text-[#a1a1aa]">{message}</span>}
            </div>
        </div>
    )
}
