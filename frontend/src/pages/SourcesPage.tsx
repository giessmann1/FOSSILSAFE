import { useState, useEffect, useCallback } from "react"
import { cn } from "@/lib/utils"
import { useDemoMode } from "@/lib/demoModeData"
import { api, SourceItem } from "@/lib/api"
import { formatLocalTimestamp } from "@/lib/format"
import { useToast } from "@/contexts/toastStore"
import AddSourceModal from "@/components/AddSourceModal"
import SourceBackupPanel from "@/components/SourceBackupPanel"
import SourcesSummary from "@/components/SourcesSummary"
import DriveStatusBanner from "@/components/DriveStatusBanner"
import ConfirmationModal from "@/components/ui/ConfirmationModal"
import { AppIcon } from "@/components/ui/AppIcon"

type SourceRecord = SourceItem

/**
 * Data sources with their backup controls (mode, change check, auto-check,
 * Back up now). Previously a tab in Settings.
 */
export default function SourcesPage() {
    const { isDemoMode } = useDemoMode()
    const { showToast } = useToast()
    const [sources, setSources] = useState<SourceRecord[]>([])
    const [sourcesLoading, setSourcesLoading] = useState(false)
    const [showSourceModal, setShowSourceModal] = useState(false)
    const [refreshKey, setRefreshKey] = useState(0)
    const [confirmModal, setConfirmModal] = useState<{
        isOpen: boolean
        title: string
        message: string
        onConfirm: () => void
        variant: 'danger' | 'info' | 'warning'
        confirmText?: string
    }>({ isOpen: false, title: '', message: '', onConfirm: () => {}, variant: 'danger' })

    const fetchSources = useCallback(async () => {
        if (isDemoMode) {
            setSources([
                { id: 1, name: 'Production NAS', type: 'smb', config: { path: '//nas/production' }, created_at: new Date().toISOString() },
                { id: 2, name: 'Cloud Archive', type: 's3', config: { endpoint: 's3.us-east-1.amazonaws.com', bucket: 'fossil-archive' }, created_at: new Date().toISOString() }
            ])
            return
        }
        setSourcesLoading(true)
        try {
            const res = await api.getSources()
            if (res.success && res.data) {
                setSources(res.data.sources as SourceRecord[])
            }
        } catch (err) {
            console.error(err)
        } finally {
            setSourcesLoading(false)
        }
    }, [isDemoMode])

    useEffect(() => {
        void fetchSources()
    }, [fetchSources])

    const handleDeleteSource = (source: SourceRecord) => {
        const srcName = source?.name || `Source #${source?.id ?? ''}`
        setConfirmModal({
            isOpen: true,
            title: `Delete Source "${srcName}"`,
            message: `Delete "${srcName}" (${(source?.source_type || source?.type || 'unknown').toUpperCase()})? Scheduled backups or archive jobs referencing this source will fail until reassigned.`,
            variant: 'danger',
            confirmText: 'Delete Source',
            onConfirm: async () => {
                if (isDemoMode) {
                    setSources(prev => prev.filter(s => s.id !== source.id))
                    return
                }
                const res = await api.deleteSource(source.id)
                if (res.success) {
                    showToast(`Deleted source "${srcName}"`, 'success')
                    void fetchSources()
                } else {
                    showToast('Failed to delete source: ' + (res.error || 'Unknown error'), 'error')
                }
            }
        })
    }

    return (
        <div className="p-4 md:p-6 space-y-6">
                <div className="space-y-6">
                    <div className="flex items-center justify-between">
                        <div>
                            <h3 className="text-xs font-bold text-white uppercase tracking-[0.25em]">Data Sources</h3>
                            <p className="text-[10px] text-[#a1a1aa] mt-1 font-bold uppercase tracking-wider">Configure SMB shares, NFS mounts, and object storage</p>
                        </div>
                        <button
                            onClick={() => setShowSourceModal(true)}
                            className="px-4 py-2 bg-primary hover:bg-green-400 text-black font-bold rounded text-[10px] uppercase tracking-[0.2em] flex items-center gap-2 shadow-[0_4px_12px_rgba(25,230,100,0.2)] transition-all"
                        >
                            <AppIcon name="add" className="text-sm" />
                            Add Source
                        </button>
                    </div>

                    <DriveStatusBanner onRegistered={() => setRefreshKey(k => k + 1)} />

                    <SourcesSummary onChecked={() => setRefreshKey(k => k + 1)} />

                    <div className="bg-[#121214] border border-[#27272a] rounded overflow-hidden">
                        <table className="w-full text-left text-xs">
                            <thead className="bg-[#18181b] text-[9px] font-bold uppercase tracking-widest text-[#a1a1aa] border-b border-[#27272a]">
                                <tr>
                                    <th className="px-6 py-4">Name</th>
                                    <th className="px-6 py-4">Type</th>
                                    <th className="px-6 py-4">Configuration</th>
                                    <th className="px-6 py-4">Created At</th>
                                    <th className="px-6 py-4">Backup</th>
                                    <th className="px-6 py-4 w-12"></th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-[#27272a]">
                                {sourcesLoading ? (
                                    <tr><td colSpan={6} className="px-6 py-8 text-center text-[#a1a1aa]">Loading sources...</td></tr>
                                ) : sources.length === 0 ? (
                                    <tr><td colSpan={6} className="px-6 py-12 text-center text-[#a1a1aa] flex flex-col items-center gap-2">
                                        <AppIcon name="folder_off" className="text-4xl opacity-50" />
                                        No sources configured
                                    </td></tr>
                                ) : sources.map((source) => {
                                    const srcType = String(source.source_type || source.type || 'smb').toLowerCase();
                                    const srcPath =
                                        source.source_path ||
                                        source.config?.path ||
                                        (source.config?.bucket ? `${source.config.bucket} @ ${source.config.endpoint || 'S3'}` : '') ||
                                        '--';
                                    return (
                                    <tr key={source.id} className="hover:bg-white/[0.02] transition-colors group">
                                        <td className="px-6 py-4 font-mono text-white font-bold">{source.name}</td>
                                        <td className="px-6 py-4">
                                            <span className={cn(
                                                "px-2 py-1 rounded border text-[9px] font-bold uppercase tracking-widest",
                                                srcType === 'smb' ? "bg-blue-500/10 text-blue-400 border-blue-500/20" :
                                                    srcType === 's3' ? "bg-orange-500/10 text-orange-400 border-orange-500/20" :
                                                        "bg-[#27272a] text-[#e4e4e7] border-[#3f3f46]"
                                            )}>
                                                {srcType}
                                            </span>
                                        </td>
                                        <td className="px-6 py-4 font-mono text-[11px] text-[#e4e4e7] truncate max-w-[260px]" title={String(srcPath)}>
                                            {srcPath}
                                        </td>
                                        <td className="px-6 py-4 text-[#a1a1aa] font-mono text-[10px] uppercase">
                                            {source.created_at ? formatLocalTimestamp(source.created_at) : '--'}
                                        </td>
                                        <td className="px-6 py-4 align-top">
                                            <SourceBackupPanel key={`${source.id}:${refreshKey}`} source={source} />
                                        </td>
                                        <td className="px-6 py-4 text-right">
                                            <button
                                                type="button"
                                                aria-label={`Delete source ${source.name}`}
                                                onClick={() => handleDeleteSource(source)}
                                                className="p-1.5 rounded text-[#a1a1aa] hover:text-destructive-text hover:bg-destructive/10 transition-colors"
                                            >
                                                <AppIcon name="delete" className="text-lg" />
                                            </button>
                                        </td>
                                    </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                </div>

            <AddSourceModal
                isOpen={showSourceModal}
                onClose={() => setShowSourceModal(false)}
                onSuccess={() => { void fetchSources() }}
            />
            <ConfirmationModal
                isOpen={confirmModal.isOpen}
                onClose={() => setConfirmModal(prev => ({ ...prev, isOpen: false }))}
                onConfirm={confirmModal.onConfirm}
                title={confirmModal.title}
                message={confirmModal.message}
                variant={confirmModal.variant}
                confirmText={confirmModal.confirmText}
            />
        </div>
    )
}
