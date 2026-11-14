// Explicit synthetic UI fixture; real API persistence is covered by backend tests.
import { createRoot } from 'react-dom/client';
import { AnalyticsReview } from '../src/components/connect/AnalyticsReview';
import { FileAnalyticsReview } from '../src/components/connect/FileAnalyticsReview';
import '../src/index.css';
import '../src/Connect.css';
const relations = { headers: { table: 'documents', key: 'doc_no', fields: { id: 'doc_no', date: 'occurred', amount: 'total' }, links: [], inherit: {} }, lines: { table: 'entries', key: 'row_no', fields: { id: 'row_no', invoice_id: 'doc_ref', amount: 'line_value' }, links: [['doc_ref', 'headers', 'doc_no']], inherit: {} } };
const readiness = { metrics: { invoice_amount: { status: 'prerequisites_present', issues: [] }, sales_line_amount: { status: 'prerequisites_present', issues: [] }, sold_quantity: { status: 'missing_prerequisites', issues: [{ role: 'lines', field: 'quantity', reason: 'incomplete_values', missing: 3 }] } } };
const response = { preview_token: 'synthetic-fixture', readiness, relationships: [{ child: 'lines', parent: 'headers', rows: 3, null_keys: 0, unmatched_keys: 0 }], unmapped_tables: [] };
window.fetch = async (input, options) => {
    const url = String(input);
    let data: object = response;
    if (url.endsWith('/schema')) data = { tables: { documents: ['doc_no','occurred','total'], entries: ['row_no','doc_ref','line_value'] }, grains: { headers: 'sales_invoice', lines: 'sales_line' }, fields: { headers: ['id','date','amount'], lines: ['id','invoice_id','amount','quantity'] }, saved_profile: { relations, grains: { headers: 'sales_invoice', lines: 'sales_line' } } };
    else if (url.endsWith('/confirm')) data = { ...response, approved: !!JSON.parse(String(options?.body || '{}')).meanings_confirmed };
    else if (url.endsWith('/analytics-preview')) data = { status: 'coverage_checked', grain_reviewed: true, readiness };
    return new Response(JSON.stringify(data), { status: 200, headers: { 'Content-Type': 'application/json' } });
};
createRoot(document.getElementById('root')!).render(<main style={{ maxWidth: 1050, margin: 'auto', padding: '1.5rem' }}><h1>Analytics review — synthetic verification</h1><p>This page uses three synthetic records. It does not approve a real database.</p><AnalyticsReview database="Synthetic POS" tables={['documents','entries']} /><FileAnalyticsReview path="fixture.csv" sheet="" domain="pharmacy" mapping={{}} options={{}} /></main>);
