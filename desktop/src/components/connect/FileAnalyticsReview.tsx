import { useState } from 'react';
import { apiFetch } from '../../utils/api';
import './AnalyticsReview.css';

type Result = { status: string; grain_reviewed?: boolean; issues?: string[]; readiness?: { metrics: Record<string, { status: string; basis?: string; issues: { role: string; field?: string; reason: string }[] }> } };
export function FileAnalyticsReview({ path, sheet, domain, mapping, options }: { path: string; sheet: string; domain: string; mapping: Record<string, string>; options: Record<string, string> }) {
    const [result, setResult] = useState<Result | null>(null);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    async function check() {
        setBusy(true); setError(''); setResult(null);
        try {
            const response = await apiFetch('/api/sources/mapping/analytics-preview', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ file_path: path, sheet_name: sheet || null, domain, mapping, source_options: options }) });
            const data = await response.json();
            if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Check the mapping and source formats.');
            setResult(data);
        } catch (e) { setError(e instanceof Error ? e.message : 'Review could not complete.'); }
        finally { setBusy(false); }
    }
    return <div className="analytics-review">
        <h4>Review calculation prerequisites</h4>
        <p>Check the full selected worksheet using these mappings. Unknown fields remain unavailable for calculation. Related files are not joined automatically.</p>
        <button type="button" className="btn-secondary" disabled={busy} onClick={check}>{busy ? 'Checking records…' : 'Check calculation coverage'}</button>
        {error && <p role="alert" className="analytics-review-error">{error}</p>}
        {result && <div aria-live="polite">
            <p>{result.status.replaceAll('_', ' ')}{result.grain_reviewed === false ? ' · Record grain still needs review.' : ''}</p>
            {result.issues?.map(issue => <p key={issue}>{issue}</p>)}
            <ul>{Object.entries(result.readiness?.metrics || {}).map(([metric, info]) => <li key={metric}>{metric.replaceAll('_', ' ')}: {info.status.replaceAll('_', ' ')}{info.basis ? ` (${info.basis.replaceAll('_', ' ')})` : ''}{info.issues.length > 0 && <ul>{info.issues.map((issue, i) => <li key={i}>{issue.role}{issue.field ? `.${issue.field}` : ''}: {issue.reason.replaceAll('_', ' ')}</li>)}</ul>}</li>)}</ul>
            <p>Saving the column mapping rechecks and saves this review with the source settings. Coverage is not proof of correct business definitions or answer accuracy.</p>
        </div>}
    </div>;
}
