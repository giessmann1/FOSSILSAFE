import { useCallback, useEffect, useState } from 'react'
import { api } from '@/lib/api'

type WaitingJob = { job_id: number; name: string; tape: string | null; stage: 'insert' | 'format' }
type DriveInfo = { state: string; name: string | null }

const POLL_MS = 5000

/** Shown on every page while a backup waits for the operator at the drive. */
export default function TapeRequestPrompt() {
    const [jobs, setJobs] = useState<WaitingJob[]>([])
    const [drive, setDrive] = useState<DriveInfo | null>(null)
    const [busy, setBusy] = useState(false)
    const [message, setMessage] = useState('')

    const load = useCallback(async () => {
        const res = await api.getWaitingJobs()
        const waiting = res.success && res.data ? res.data.jobs : []
        setJobs(waiting)
        if (waiting.length) {
            const det = await api.getInsertedTape()
            setDrive(det.success && det.data ? { state: det.data.state, name: det.data.name } : null)
        } else {
            setMessage('')
        }
    }, [])

    useEffect(() => {
        queueMicrotask(() => void load())
        const timer = window.setInterval(() => void load(), POLL_MS)
        return () => window.clearInterval(timer)
    }, [load])

    if (!jobs.length) return null
    const job = jobs[0]
    const tape = job.tape || 'the next tape'
    const otherTapeInDrive = drive?.state === 'registered' && drive.name && drive.name !== job.tape

    const eject = async () => {
        setBusy(true)
        const res = await api.ejectDriveTape()
        setBusy(false)
        setMessage(res.success ? 'Tape ejected. Take it out and insert a blank tape.' : (res.error || 'Could not eject the tape'))
        void load()
    }

    const approve = async () => {
        setBusy(true)
        const res = await api.approveJobFormat(job.job_id)
        setBusy(false)
        setMessage(res.success ? `Formatting ${tape}; the backup continues afterwards (see Jobs).` : (res.error || 'Could not start formatting'))
        void load()
    }

    let instruction: string
    if (job.stage === 'format') {
        instruction = `The new tape ${tape} is not formatted yet. Format it to continue, or eject it and insert another tape.`
    } else if (otherTapeInDrive) {
        instruction = `${drive?.name} is in the drive. Press Eject, then insert a blank tape: it is registered as ${tape} automatically.`
    } else {
        instruction = `Insert a blank tape: it is registered as ${tape} automatically. Label it ${tape}.`
    }

    const btn = "h-7 px-3 rounded text-[10px] font-bold uppercase tracking-wider disabled:opacity-50"
    return (
        <div role="alert" className="mb-4 p-3 rounded border border-amber-500/40 bg-amber-500/10 flex flex-wrap items-center justify-between gap-3">
            <div className="text-xs text-amber-100 space-y-0.5">
                <div className="font-bold text-amber-200">
                    Backup "{job.name}" (job #{job.job_id}) needs tape <span className="font-mono">{tape}</span>
                    {jobs.length > 1 && <span className="font-normal text-amber-200/70"> · {jobs.length - 1} more job(s) waiting</span>}
                </div>
                <div>{instruction}</div>
                {message && <div className="text-amber-200/80">{message}</div>}
            </div>
            <div className="flex items-center gap-2 shrink-0">
                {job.stage === 'format' && (
                    <button type="button" disabled={busy} onClick={() => void approve()}
                        className={`${btn} bg-amber-500/30 text-amber-100 hover:bg-amber-500/40`}>
                        Format {tape} &amp; continue
                    </button>
                )}
                {(job.stage === 'format' || otherTapeInDrive) && (
                    <button type="button" disabled={busy} onClick={() => void eject()}
                        className={`${btn} border border-amber-500/40 text-amber-100 hover:bg-amber-500/20`}>
                        Eject
                    </button>
                )}
            </div>
        </div>
    )
}
