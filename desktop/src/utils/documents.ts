import { apiFetch } from './api';

export function isDocumentUpload(name: string): boolean {
    return /\.(txt|pdf|docx)$/i.test(name);
}

export async function indexLocalDocument(filePath: string, domain: string) {
    const response = await apiFetch('/api/kb/ingest', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ file_path: filePath, domain }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'Document indexing failed.');
    return data as { file_id: string; total_chunks: number; filename: string };
}
