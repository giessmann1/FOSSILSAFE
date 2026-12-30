import { useCallback, useEffect, useState } from "react"
import { api, DeletedTape } from "@/lib/api"

function formatBytes(n?: number | null): string {
    if (!n) return '—'
    const units = ['B', 'KB', 'MB', 'GB', 'TB']
    let v = n
    let i = 0
    while (v >= 1000 && i < units.length - 1) { v /= 1000; i++ }
    return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`
}

/** Tapes deleted from the library whose cartridges may still be on the shelf. */
export default function DeletedTapesList() {
    const [rows, setRows] = useState<DeletedTape[] | null>(null)
    const [message, setMessage] = useState('')

    const load = useCallback(async () => {
        const res = await api.getReservedTapeNames()
        setRows(res.success && res.data ? res.data.reserved : [])
    }, [])

    useEffect(() => { queueMicrotask(() => { void load() }) }, [load])

    const release = async (barcode: string) => {
        const res = await api.releaseReservedTapeName(barcode)
        if (res.success) {
            setMessage(`${barcode} forgotten completely; the name may be used for a new tape.`)
            void load()
        } else {
            setMessage(res.error || 'Could not release the name')
        }
    }

    return (
        <div className="flex-1 overflow-auto bg-[#09090b] custom-scrollbar p-4 md:p-6 space-y-3">
            <p className="text-[10px] text-[#a1a1aa]">
                Tapes deleted from the library. FossilSafe no longer counts their files as backed up, and their
                names are never given to new tapes, because the labels may still exist. Inserting such a cartridge
                shows it as an unassigned tape. <span className="text-[#71717a]">Release name</span> forgets the tape completely.
            </p>
            {message && <div className="text-[10px] text-primary">{message}</div>}
            <table className="w-full text-left text-xs border-collapse">
                <thead className="bg-[#18181b] border-b border-[#27272a] text-[10px] font-bold uppercase tracking-[0.15em] text-[#a1a1aa]">
                    <tr>
                        <th className="px-4 py-3">Name</th>
                        <th className="px-4 py-3">Deleted</th>
                        <th className="px-4 py-3">Files</th>
                        <th className="px-4 py-3">Data</th>
                        <th className="px-4 py-3">Sources</th>
                        <th className="px-4 py-3">Serial</th>
                        <th className="px-4 py-3 w-24"></th>
                    </tr>
                </thead>
                <tbody className="divide-y divide-[#27272a]">
                    {rows === null ? (
                        <tr><td colSpan={7} className="px-4 py-6 text-center text-[#a1a1aa]">Loading…</td></tr>
                    ) : rows.length === 0 ? (
                        <tr><td colSpan={7} className="px-4 py-6 text-center text-[#a1a1aa]">No deleted tapes</td></tr>
                    ) : rows.map(r => (
                        <tr key={r.barcode} className="hover:bg-white/[0.02]">
                            <td className="px-4 py-3 font-mono font-bold text-white">{r.barcode}</td>
                            <td className="px-4 py-3 text-[#a1a1aa] font-mono text-[10px]">{r.deleted_at ? new Date(r.deleted_at).toLocaleString() : '—'}</td>
                            <td className="px-4 py-3 text-[#e4e4e7]">{r.files ?? '—'}</td>
                            <td className="px-4 py-3 text-[#e4e4e7]">{formatBytes(r.bytes)}</td>
                            <td className="px-4 py-3 text-[#e4e4e7]">{r.sources?.length ? r.sources.join(', ') : '—'}</td>
                            <td className="px-4 py-3 text-[#71717a] font-mono text-[10px]">{r.serial || '—'}</td>
                            <td className="px-4 py-3 text-right">
                                <button type="button" onClick={() => void release(r.barcode)}
                                    className="h-6 px-2 rounded border border-[#3f3f46] text-[10px] font-bold uppercase text-[#a1a1aa] hover:text-white">
                                    Release name
                                </button>
                            </td>
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    )
}
