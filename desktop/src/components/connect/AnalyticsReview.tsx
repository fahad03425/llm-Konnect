import { useState } from 'react';
import { apiFetch } from '../../utils/api';
import './AnalyticsReview.css';

type Relation = { table: string; key: string; identity_kind?: string; fields: Record<string, string>; links: string[][]; inherit: Record<string, string[]> };
type Schema = { tables: Record<string, string[]>; grains: Record<string, string>; fields: Record<string, string[]>; inheritance?: Record<string, Record<string, string[]>>; saved_profile?: { relations: Record<string, Relation>; grains: Record<string, string>; policies?: Record<string, string> } };
type Preview = { preview_token: string; approved?: boolean; unmapped_tables: string[]; relationships: { child: string; parent: string; rows: number; null_keys: number; unmatched_keys: number }[]; readiness: { metrics: Record<string, { status: string; basis?: string; issues: { role: string; field?: string; reason: string; missing?: number }[] }> } };
const label = (value: string) => value.replaceAll('_', ' ');

export function AnalyticsReview({ database, tables, domain = "pharmacy" }: { database: string; tables: string[]; domain?: string }) {
    const [schema, setSchema] = useState<Schema | null>(null);
    const [relations, setRelations] = useState<Record<string, Relation>>({});
    const [grains, setGrains] = useState<Record<string, string>>({});
    const [policies, setPolicies] = useState<Record<string, string>>({});
    const [preview, setPreview] = useState<Preview | null>(null);
    const [confirmed, setConfirmed] = useState(false);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const invalidate = () => { setPreview(null); setConfirmed(false); setError(''); };
    async function request(stage: string, body: object) {
        const response = await apiFetch(`/api/sources/analytics-review/${stage}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ database_name: database, tables, ...body, domain }) });
        const data = await response.json();
        if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Review could not complete. Check the selected mappings.');
        return data;
    }
    async function load() {
        setBusy(true); setError(''); invalidate();
        try {
            const next: Schema = await request('schema', {}); setSchema(next);
            const saved = next.saved_profile;
            setRelations(Object.fromEntries(Object.entries(saved?.relations || {}).map(([role, spec]) => [role, { ...spec, links: spec.links || [], inherit: spec.inherit || {} }])));
            setGrains(saved?.grains || {}); setPolicies(saved?.policies || {});
        } catch (e) { setError(e instanceof Error ? e.message : 'Could not load the database.'); }
        finally { setBusy(false); }
    }
    function update(role: string, value: Relation) { invalidate(); setRelations(previous => ({ ...previous, [role]: value })); }
    async function check(approve = false) {
        setBusy(true); setError('');
        try { setPreview(await request(approve ? 'confirm' : 'preview', { relations, grains, policies, preview_token: preview?.preview_token, meanings_confirmed: confirmed })); }
        catch (e) { setPreview(null); setConfirmed(false); setError(e instanceof Error ? e.message : 'Review failed.'); }
        finally { setBusy(false); }
    }
    return <details className="analytics-review">
        <summary>Review calculations, record types and relationships</summary>
        <p>After importing this database, map the records used for calculations. Document ingestion can continue independently. A successful check confirms data coverage; review the business meanings before approval.</p>
        <button type="button" className="btn-secondary" disabled={busy} onClick={load}>{busy ? 'Checking…' : schema ? 'Reload saved review' : 'Load analytics review'}</button>
        {error && <p role="alert" className="analytics-review-error">{error}</p>}
        {schema && <fieldset disabled={busy}>
            <legend>Selected database: {database}</legend>
            {Object.entries(schema.tables).map(([table, columns]) => {
                const assigned = Object.keys(relations).find(role => relations[role].table === table) || '';
                const spec = relations[assigned];
                return <section key={table} className="analytics-relation">
                    <h4>{table}</h4>
                    <label>These records represent<select value={assigned} onChange={e => {
                        const next = { ...relations }; if (assigned) delete next[assigned];
                        if (e.target.value) next[e.target.value] = { table, key: '', fields: {}, links: [], inherit: {} };
                        setRelations(next); const nextGrains = { ...grains }; delete nextGrains[assigned]; setGrains(nextGrains); invalidate();
                    }}><option value="">Not used for calculations</option>{Object.keys(schema.grains).map(role => <option key={role} value={role} disabled={!!relations[role] && role !== assigned}>{label(schema.grains[role])}</option>)}</select></label>
                    {assigned && <>
                        <label>Confirm one row represents<select value={grains[assigned] || ''} onChange={e => { setGrains({ ...grains, [assigned]: e.target.value }); invalidate(); }}><option value="">Choose record grain</option><option value={schema.grains[assigned]}>{label(schema.grains[assigned])}</option></select></label>
                        <label>Unique record key<select value={spec.key} onChange={e => update(assigned, { ...spec, key: e.target.value, fields: { ...spec.fields, id: e.target.value } })}><option value="">Select column</option>{columns.map(c => <option key={c}>{c}</option>)}</select></label>
                        <label>Key type<select value={spec.identity_kind || 'primary_key'} onChange={e => update(assigned, { ...spec, identity_kind: e.target.value })}><option value="primary_key">Declared primary key</option><option value="approved_unique_business_key">Reviewed unique business key</option></select></label>
                        <details><summary>Map calculation fields</summary><div className="analytics-fields">{schema.fields[assigned].filter(f => f !== 'id').map(field => <label key={field}>{label(field)}<select value={spec.fields[field] || ''} onChange={e => { const fields = { ...spec.fields }; if (e.target.value) fields[field] = e.target.value; else delete fields[field]; update(assigned, { ...spec, fields }); }}><option value="">Not available / not verified</option>{columns.map(c => <option key={c}>{c}</option>)}</select></label>)}</div></details>
                        <details><summary>Review relationships ({spec.links.length})</summary>
                            <p>Choose a child column and its unique parent key. Checks reject duplicate parent keys and unmatched nonempty child keys.</p>
                            {spec.links.map((link, i) => <div className="analytics-link" key={i}>
                                <label>Child field<select value={link[0]} onChange={e => update(assigned, { ...spec, links: spec.links.map((v, j) => j === i ? [e.target.value, v[1], v[2]] : v) })}><option value="">Choose mapped column</option>{Array.from(new Set(Object.values(spec.fields))).map(c => <option key={c}>{c}</option>)}</select></label>
                                <label>Parent records<select value={link[1]} onChange={e => update(assigned, { ...spec, inherit: {}, links: spec.links.map((v, j) => j === i ? [v[0], e.target.value, ''] : v) })}><option value="">Choose parent</option>{Object.keys(relations).filter(r => r !== assigned).map(r => <option key={r} value={r}>{label(r)}</option>)}</select></label>
                                <label>Parent key<select value={link[2]} onChange={e => update(assigned, { ...spec, links: spec.links.map((v, j) => j === i ? [v[0], v[1], e.target.value] : v) })}><option value="">Choose mapped column</option>{Array.from(new Set(Object.values(relations[link[1]]?.fields || {}))).map(c => <option key={c}>{c}</option>)}</select></label>
                                <button type="button" className="btn-secondary" onClick={() => update(assigned, { ...spec, links: spec.links.filter((_, j) => j !== i), inherit: {} })}>Remove relationship</button>
                            </div>)}
                            <button type="button" className="btn-secondary" onClick={() => update(assigned, { ...spec, links: [...spec.links, ['', '', '']] })}>Add relationship</button>
                        </details>
                        <details><summary>Use context from a linked parent</summary><p>Only choose fields whose meaning is identical at both record levels. Existing conflicting values will block approval.</p>
                            <div className="analytics-fields">{schema.fields[assigned].filter(field => spec.links.some(l => schema.inheritance?.[assigned]?.[l[1]]?.includes(field))).map(field => <label key={field}>{label(field)}<select value={spec.inherit[field]?.join('|') || ''} onChange={e => { const inherit = { ...spec.inherit }; if (e.target.value) inherit[field] = e.target.value.split('|'); else delete inherit[field]; update(assigned, { ...spec, inherit }); }}><option value="">Do not inherit</option>{spec.links.filter(l => relations[l[1]] && schema.inheritance?.[assigned]?.[l[1]]?.includes(field)).flatMap(l => Object.keys(relations[l[1]].fields).filter(f => f === field).map(f => <option key={l[1] + f} value={`${l[1]}|${f}`}>{label(l[1])}: {label(f)}</option>))}</select></label>)}</div>
                        </details>
                    </>}
                </section>;
            })}
            <label>Inventory price / quantity relationship<select value={policies.stock_price_basis || ''} onChange={e => { setPolicies(e.target.value ? { stock_price_basis: e.target.value } : {}); invalidate(); }}><option value="">Unverified — ask before valuation</option><option value="same_native_unit">Prices and quantities use the same verified native unit</option><option value="main_unit_with_sub_items">Main-unit prices; sub-items use the verified pack size</option></select></label>
            <button type="button" className="btn-primary" onClick={() => check()}>Check records and calculation prerequisites</button>
            {preview && <div aria-live="polite">
                <h4>Calculation prerequisite review</h4>
                <p>Coverage does not establish currency, net-sales policy, unit conversion or answer accuracy.</p>
                <ul>{Object.entries(preview.readiness.metrics).map(([metric, value]) => <li key={metric}><strong>{label(metric)}:</strong> {label(value.status)}{value.basis ? ` (${label(value.basis)})` : ''}{value.issues.length > 0 && <ul>{value.issues.map((issue, i) => <li key={i}>{label(issue.role)}{issue.field ? ` · ${label(issue.field)}` : ''}: {label(issue.reason)}{issue.missing != null ? ` (${issue.missing} records)` : ''}</li>)}</ul>}</li>)}</ul>
                {preview.relationships.map((r, i) => <p key={i}>{label(r.child)} → {label(r.parent)}: {r.rows} records; {r.unmatched_keys} unmatched keys; {r.null_keys} empty keys.</p>)}
                {preview.unmapped_tables.length > 0 && <p>Not mapped for calculation: {preview.unmapped_tables.join(', ')}</p>}
                <label className="analytics-confirm"><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} />I reviewed record grains, field meanings, relationship keys and any unit policy selected above.</label>
                <button type="button" className="btn-primary" disabled={!confirmed || !!preview.approved} onClick={() => check(true)}>{preview.approved ? 'Analytics mapping saved' : 'Approve analytics mapping'}</button>
            </div>}
        </fieldset>}
    </details>;
}
