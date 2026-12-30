import { useState } from "react"
import { api } from "@/lib/api"

/** Inline editor for the number of blank, not yet registered tapes on the shelf. */
export default function TapeStockEditor({ value, onSaved, compact = false }: { value: number; onSaved?: (n: number) => void; compact?: boolean }) {
    const [editing, setEditing] = useState(false)
    const [draft, setDraft] = useState(String(value))
    const [error, setError] = useState('')

    const save = async () => {
        const n = Number(draft)
        if (!Number.isInteger(n) || n < 0) {
            setError('Enter a whole number ≥ 0')
            return
        }
        const res = await api.setTapeStock(n)
        if (res.success && res.data) {
            setEditing(false)
            setError('')
            onSaved?.(res.data.blank_tapes_in_stock)
        } else {
            setError(res.error || 'Could not save')
        }
    }

    if (!editing) {
        return (
            <button type="button" onClick={() => { setDraft(String(value)); setEditing(true) }}
                className={compact ? "text-[9px] text-primary uppercase font-bold hover:underline" : "h-7 px-2 rounded border border-[#3f3f46] text-[10px] font-bold uppercase text-[#a1a1aa] hover:text-white"}>
                Edit
            </button>
        )
    }
    return (
        <div className="flex items-center gap-1">
            <input type="number" min={0} value={draft} autoFocus
                onChange={e => setDraft(e.target.value)}
                onKeyDown={e => { if (e.key === 'Enter') void save(); if (e.key === 'Escape') setEditing(false) }}
                className="h-6 w-16 rounded border border-[#27272a] bg-[#18181b] px-1 text-[11px] text-white font-mono" />
            <button type="button" onClick={() => void save()} className="text-[9px] text-primary uppercase font-bold">Save</button>
            {error && <span className="text-[9px] text-red-400">{error}</span>}
        </div>
    )
}
