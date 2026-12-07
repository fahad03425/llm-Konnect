import {
    type AnomalyFinding,
    type AnomalyRecordReference,
    formatAnomalyType,
    formatFindingValue,
} from '../types/anomaly';

export type PharmacyAlertCategory = 'cash_billing' | 'stock_rates' | 'sales_demand';

export interface PharmacyLitePresentation {
    category: PharmacyAlertCategory;
    categoryLabel: string;
    shortType: string;
    severityLabel: string;
    headline: string;
    summary: string;
    actionTip: string;
    referenceText: string;
    valueDisplay: string;
    expectedDisplay: string;
    rupeeImpact: number | null;
    triageLabel: string;
    isReviewed: boolean;
}

const MONTH_SHORT = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

export const PHARMACY_ALERT_CATEGORIES: { id: PharmacyAlertCategory; label: string; description: string }[] = [
    { id: 'cash_billing', label: 'Cash & Bills', description: 'Discounts, returns, double bills & billing mistakes' },
    { id: 'stock_rates', label: 'Stock & Rates', description: 'Missing stock, low stock & medicine rate changes' },
    { id: 'sales_demand', label: 'Medicine Demand', description: 'Sudden jumps or drops in medicine sales' },
];

export function formatLitePharmacySeverity(sev?: string | null): string {
    const clean = String(sev || 'medium').toLowerCase();
    if (clean === 'critical' || clean === 'high') return 'Check Today';
    if (clean === 'low') return 'Note';
    return 'Worth Checking';
}

export function formatLitePharmacyTriage(status?: string | null): string {
    const clean = String(status || 'open').toLowerCase();
    if (clean === 'acknowledged') return 'Checked';
    if (clean === 'resolved') return 'Fixed';
    if (clean === 'dismissed') return 'Ignored';
    return 'Needs Check';
}

export function isFindingReviewed(finding: Partial<AnomalyFinding>): boolean {
    const st = String(finding.triage_status || 'open').toLowerCase();
    return st === 'acknowledged' || st === 'resolved' || st === 'dismissed';
}

export function getPharmacyAlertCategory(anomalyType?: string | null): PharmacyAlertCategory {
    const t = String(anomalyType || '').toLowerCase();
    if (
        t === 'stock_movement_mismatch' ||
        t === 'stock_level_anomaly' ||
        t === 'medicine_price_anomaly' ||
        t === 'expiry_anomaly'
    ) {
        return 'stock_rates';
    }
    if (t === 'medicine_demand_anomaly' || t === 'unusual_quantity' || t === 'product_sales_anomaly') {
        return 'sales_demand';
    }
    return 'cash_billing';
}

export function getPharmacyCategoryLabel(cat: PharmacyAlertCategory): string {
    return PHARMACY_ALERT_CATEGORIES.find((c) => c.id === cat)?.label || 'Cash & Bills';
}

export function formatLitePharmacyType(anomalyType?: string | null): string {
    const t = String(anomalyType || '').toLowerCase();
    switch (t) {
        case 'duplicate_invoice':
            return 'Double Bill';
        case 'conflicting_invoice_header':
            return 'Bill Number Mismatch';
        case 'transaction_spike':
            return 'Unusually Big Bill';
        case 'abnormal_refund':
        case 'refund_surge':
        case 'refund_anomaly':
        case 'return_rate_anomaly':
            return 'Too Many Returns';
        case 'unusual_discount':
            return 'High Discount Given';
        case 'negative_or_zero_price':
            return 'Rs 0 / Wrong Price';
        case 'stock_movement_mismatch':
            return 'Missing Stock';
        case 'medicine_demand_anomaly':
            return 'Medicine Demand Shift';
        case 'unusual_quantity':
            return 'Large Quantity Sold';
        case 'medicine_price_anomaly':
            return 'Rate Changed';
        case 'stock_level_anomaly':
            return 'Stock Level Check';
        case 'expiry_anomaly':
            return 'Expiry Alert';
        case 'margin_erosion':
            return 'Sold Below Cost';
        case 'expense_spike':
            return 'High Expense';
        default:
            return formatAnomalyType(anomalyType || undefined);
    }
}

function formatPkr(amount: number): string {
    const abs = Math.abs(amount);
    const hasDecimals = Math.abs(abs - Math.round(abs)) >= 0.01;
    const formatted = abs.toLocaleString('en-PK', {
        minimumFractionDigits: hasDecimals ? 2 : 0,
        maximumFractionDigits: hasDecimals ? 2 : 0,
    });
    return amount < 0 ? `-Rs ${formatted}` : `Rs ${formatted}`;
}

function formatShortDate(raw?: string | null): string {
    if (!raw) return '';
    const str = String(raw).trim();
    const ymd = str.match(/^(\d{4})[/-](\d{1,2})[/-](\d{1,2})/);
    if (ymd) {
        const mIdx = parseInt(ymd[2], 10) - 1;
        const day = parseInt(ymd[3], 10);
        if (mIdx >= 0 && mIdx < 12) return `${day} ${MONTH_SHORT[mIdx]}`;
    }
    const dmy = str.match(/^(\d{1,2})[/-](\d{1,2})[/-](\d{4})/);
    if (dmy) {
        const day = parseInt(dmy[1], 10);
        const mIdx = parseInt(dmy[2], 10) - 1;
        if (mIdx >= 0 && mIdx < 12) return `${day} ${MONTH_SHORT[mIdx]}`;
    }
    return str.slice(0, 10);
}

function toFiniteNumber(val: unknown): number | null {
    if (val === null || val === undefined || val === '' || typeof val === 'boolean') return null;
    const n = Number(val);
    return Number.isFinite(n) ? n : null;
}

function formatLiteValue(finding: AnomalyFinding, fallbackCurrency = 'PKR'): string {
    const rawVal = finding.observed_value ?? finding.metric_value;
    const num = toFiniteNumber(rawVal);
    const unit = String(finding.unit || '').trim();
    const upperUnit = unit.toUpperCase();

    if (num !== null) {
        if (unit === 'percent' || unit === '%') {
            return `${num.toFixed(1)}%`;
        }
        if (unit === 'units') {
            return `${num.toLocaleString('en-PK', { maximumFractionDigits: 2 })} packs`;
        }
        if (unit === 'rows') {
            return `${num.toLocaleString('en-PK')} entries`;
        }
        if (unit === 'orders') {
            return `${num.toLocaleString('en-PK')} bills`;
        }
        if (upperUnit === 'PKR' || upperUnit === 'RS' || (!unit && fallbackCurrency.toUpperCase() === 'PKR')) {
            return formatPkr(num);
        }
    }
    return formatFindingValue(rawVal, finding.unit, fallbackCurrency);
}

function cleanExpectedText(finding: AnomalyFinding): string {
    const rawExpected = String(finding.expected_range || '').trim();
    const refNum = toFiniteNumber(finding.reference_value);
    const unit = String(finding.unit || '').trim();
    const upperUnit = unit.toUpperCase();

    if (rawExpected) {
        const cleaned = rawExpected
            .replace(/\bPKR\s*/gi, 'Rs ')
            .replace(/mean\s*±\s*[\d.]+[σs]/gi, 'Usual store range')
            .replace(/±\s*[\d.]+\s*σ/gi, '')
            .replace(/\bstd(?:dev)?\b/gi, 'usual variation')
            .trim();
        if (cleaned && !/z-?score|iqr|sigma|σ/i.test(cleaned)) {
            return cleaned;
        }
    }

    if (refNum !== null) {
        if (unit === 'percent' || unit === '%') return `Usually around ${refNum.toFixed(1)}%`;
        if (unit === 'units') return `Usually around ${refNum.toLocaleString('en-PK', { maximumFractionDigits: 1 })} packs`;
        if (upperUnit === 'PKR' || upperUnit === 'RS' || !unit) return `Usually around ${formatPkr(refNum)}`;
        return `Usually around ${formatFindingValue(refNum, unit, 'PKR')}`;
    }

    return 'Within normal store range';
}

function stripTechnicalJargon(text: string): string {
    return text
        .replace(/\bPKR\s*/g, 'Rs ')
        .replace(/\([^)]*(?:standard deviation|sigma|σ|z-?score|iqr)[^)]*\)/gi, '')
        .replace(/\bextreme statistical outlier\b/gi, 'much higher than usual')
        .replace(/\bstatistical outlier\b/gi, 'unusual value')
        .replace(/\bnon-positive unit price\b/gi, 'Rs 0 or negative price')
        .replace(/\s{2,}/g, ' ')
        .replace(/\s+\./g, '.')
        .trim();
}

export function formatLiteRecordLocation(ref: AnomalyRecordReference): string {
    const parts: string[] = [];
    const fields = ref.fields || {};
    const product = fields.product_name || ref.product_id;
    const invoice = ref.invoice_id || fields.invoice_id || ref.order_id;
    const cashier = fields.cashier_name;

    if (invoice) parts.push(`Bill #${invoice}`);
    if (product) parts.push(String(product));
    if (cashier) parts.push(`Cashier: ${cashier}`);
    if (ref.date) parts.push(formatShortDate(ref.date));
    if (parts.length === 0) {
        if (ref.table_name) parts.push(ref.table_name);
        else if (ref.source_file) parts.push(ref.source_file.split(/[\\/]/).pop() || ref.source_file);
        if (ref.source_row != null) parts.push(`Entry #${ref.source_row}`);
    }
    return parts.join(' · ') || 'POS Record';
}

function buildReferenceText(finding: AnomalyFinding): string {
    const m = finding.metadata || finding.record || {};
    const refs = finding.affected_records || [];
    const first = refs[0];

    const parts: string[] = [];
    const invoice = m.invoice_id || first?.invoice_id || m.order_id || first?.order_id;
    const product = m.product_name || m.product || m.medicine_name || first?.fields?.product_name || first?.product_id;
    const dateRaw = finding.detected_date || m.date || first?.date;
    const count = finding.affected_count || refs.length || 0;

    if (invoice) parts.push(`Bill #${invoice}`);
    if (product && String(product) !== String(invoice)) parts.push(String(product));
    if (dateRaw) parts.push(formatShortDate(String(dateRaw)));
    if (count > 1) parts.push(`${count} entries`);

    if (parts.length > 0) return parts.join(' · ');
    if (finding.source_row != null) return `Entry #${finding.source_row}`;
    return 'From your POS records';
}

function estimateRupeeImpact(finding: AnomalyFinding): number | null {
    const m = finding.metadata || finding.record || {};
    const t = String(finding.anomaly_type || '').toLowerCase();
    const unit = String(finding.unit || '').trim().toUpperCase();

    if (t === 'unusual_discount') {
        const val = toFiniteNumber(finding.observed_value ?? m.discount ?? m.discount_amount);
        return val !== null && val > 0 ? val : null;
    }
    if (t === 'abnormal_refund' || t === 'refund_surge' || t === 'refund_anomaly') {
        const val = toFiniteNumber(m.total_refund_amount ?? m.total_refund ?? m.order_refund);
        return val !== null && val > 0 ? val : null;
    }
    if (t === 'duplicate_invoice') {
        const amt = toFiniteNumber(m.amount ?? finding.observed_value);
        return amt !== null && amt > 0 ? amt : null;
    }
    if (t === 'transaction_spike' || t === 'expense_spike') {
        const val = toFiniteNumber(finding.observed_value ?? finding.metric_value);
        return val !== null && val > 0 ? val : null;
    }
    if (t === 'margin_erosion') {
        const loss = toFiniteNumber(m.loss_per_unit);
        return loss !== null && loss > 0 ? loss : null;
    }
    if (unit === 'PKR' || unit === 'RS') {
        const val = toFiniteNumber(finding.observed_value ?? finding.metric_value);
        return val !== null && val > 0 ? val : null;
    }
    return null;
}

export function getPharmacyLitePresentation(
    finding: AnomalyFinding,
    currency = 'PKR'
): PharmacyLitePresentation {
    const t = String(finding.anomaly_type || '').toLowerCase();
    const m = finding.metadata || finding.record || {};
    const category = getPharmacyAlertCategory(t);
    const categoryLabel = getPharmacyCategoryLabel(category);
    const shortType = formatLitePharmacyType(t);
    const severityLabel = formatLitePharmacySeverity(finding.severity);
    const valueDisplay = formatLiteValue(finding, currency || 'PKR');
    const expectedDisplay = cleanExpectedText(finding);
    const referenceText = buildReferenceText(finding);
    const rupeeImpact = estimateRupeeImpact(finding);
    const triageLabel = formatLitePharmacyTriage(finding.triage_status);
    const isReviewed = isFindingReviewed(finding);

    const inv = m.invoice_id || m.order_id || finding.affected_records?.[0]?.invoice_id || '';
    const prod = m.product_name || m.product || m.medicine_name || finding.affected_records?.[0]?.fields?.product_name || finding.affected_records?.[0]?.product_id || '';
    const obsNum = toFiniteNumber(finding.observed_value ?? finding.metric_value);

    let headline = finding.title ? stripTechnicalJargon(finding.title) : shortType;
    let summary = '';
    let actionTip = 'Review the related bill or stock entry in your POS.';

    switch (t) {
        case 'duplicate_invoice': {
            const cnt = toFiniteNumber(m.duplicate_count) ?? finding.affected_count ?? 2;
            const amt = toFiniteNumber(m.amount);
            headline = inv ? `Double bill #${inv}` : 'Same bill entered twice';
            summary = `Bill ${inv ? `#${inv}` : 'entry'}${amt ? ` (${formatPkr(amt)})` : ''} appears ${cnt} times with identical details.`;
            actionTip = 'Check if the customer was billed twice or if the same file was imported again.';
            break;
        }
        case 'conflicting_invoice_header': {
            headline = inv ? `Bill #${inv} has mismatched details` : 'Bill number used twice with different details';
            summary = `Bill ${inv ? `#${inv}` : ''} appears more than once with different dates, amounts, or customer details.`;
            actionTip = 'Check if two counters used the same bill number or if a bill was edited after printing.';
            break;
        }
        case 'transaction_spike': {
            headline = inv ? `Unusually big bill #${inv}` : 'Unusually big bill';
            summary = `This bill of ${valueDisplay} is much higher than your store's normal bills (${expectedDisplay}).`;
            actionTip = 'Confirm if this was a bulk/clinic order or if an extra zero was typed by mistake.';
            break;
        }
        case 'unusual_discount': {
            const pct = toFiniteNumber(m.discount_pct);
            headline = pct
                ? `High ${pct.toFixed(0)}% discount${prod ? ` on ${prod}` : inv ? ` on bill #${inv}` : ''}`
                : `High discount given${inv ? ` on bill #${inv}` : ''}`;
            summary = `A discount of ${valueDisplay}${pct ? ` (${pct.toFixed(1)}%)` : ''} was given, which is much higher than your normal counter discount.`;
            actionTip = 'Confirm with the cashier if this discount was approved by the owner or manager.';
            break;
        }
        case 'negative_or_zero_price': {
            headline = prod ? `${prod} billed at Rs 0 or negative` : 'Medicine billed at Rs 0 or negative';
            summary = `${prod ? `'${prod}'` : 'An item'}${inv ? ` on bill #${inv}` : ''} was recorded with a price of ${valueDisplay}.`;
            actionTip = 'Check if this was a free sample/bonus pack or a missed price entry at the counter.';
            break;
        }
        case 'abnormal_refund':
        case 'refund_surge':
        case 'refund_anomaly':
        case 'return_rate_anomaly': {
            const entity = m.entity_id || m.cashier_name || prod || '';
            const cnt = toFiniteNumber(m.refund_count ?? finding.affected_count);
            const tot = toFiniteNumber(m.total_refund_amount ?? m.total_refund);
            headline = entity ? `Too many returns: ${entity}` : 'Unusually high returns';
            summary = `${entity ? `'${entity}'` : 'This record'} has ${cnt ? `${cnt} returns` : 'more returns than usual'}${tot ? ` totaling ${formatPkr(tot)}` : ''}.`;
            actionTip = 'Verify that returned medicines were put back into physical stock and authorized.';
            break;
        }
        case 'stock_movement_mismatch': {
            headline = prod ? `Missing stock: ${prod}` : 'Stock count does not match sales';
            summary = `${prod ? `'${prod}'` : 'This medicine'} shows less stock on hand than expected from your purchases and sales.`;
            actionTip = 'Count physical packs on the shelf and check for unbilled counter sales or damaged packs.';
            break;
        }
        case 'stock_level_anomaly': {
            const kind = String(m.kind || '').toLowerCase();
            const lowerTitle = String(finding.title || '').toLowerCase();
            const isNeg = obsNum !== null && obsNum < 0;
            const isOut = kind === 'shortage' || (obsNum !== null && obsNum <= 0) || lowerTitle.includes('out of stock');
            const isOverstock =
                kind === 'overstock' ||
                lowerTitle.includes('accumulation') ||
                lowerTitle.includes('overstock') ||
                lowerTitle.includes('excess');

            if (isOverstock) {
                headline = prod ? `Extra / Overstock: ${prod}` : 'Unusually high stock level';
                summary = `${prod ? `'${prod}'` : 'This medicine'} has unusually high stock (${valueDisplay}) compared to your normal stock levels (${expectedDisplay}).`;
                actionTip = 'Check if a purchase quantity was entered twice, or hold off reordering until current stock sells.';
            } else if (isNeg) {
                headline = prod ? `Negative stock: ${prod}` : 'Negative stock recorded';
                summary = `${prod ? `'${prod}'` : 'This item'} shows ${valueDisplay} in stock, meaning sales were entered without adding purchase stock.`;
                actionTip = 'Enter the missing supplier purchase invoice or update the opening stock count.';
            } else if (isOut) {
                headline = prod ? `Out of stock: ${prod}` : 'Medicine out of stock';
                summary = `${prod ? `'${prod}'` : 'This medicine'} is currently at ${valueDisplay} in your inventory records.`;
                actionTip = 'Check shelf stock and add this medicine to your next distributor order.';
            } else {
                headline = prod ? `Low stock alert: ${prod}` : 'Low stock alert';
                summary = `${prod ? `'${prod}'` : 'This item'} is running low (${valueDisplay}) compared to normal stock levels (${expectedDisplay}).`;
                actionTip = 'Check shelf stock and add this medicine to your next distributor order.';
            }
            break;
        }
        case 'medicine_price_anomaly': {
            const lowerTitle = String(finding.title || '').toLowerCase();
            const refNum = toFiniteNumber(finding.reference_value ?? m.median_price ?? m.expected_price);
            const isDrop =
                (obsNum !== null && refNum !== null && obsNum < refNum) ||
                lowerTitle.includes('drop') ||
                lowerTitle.includes('low') ||
                lowerTitle.includes('below');
            headline = prod
                ? `Rate ${isDrop ? 'dropped' : 'increased'}: ${prod}`
                : 'Medicine selling rate changed';
            summary = `${prod ? `'${prod}'` : 'This medicine'} was sold at ${valueDisplay}, which differs from its usual rate (${expectedDisplay}).`;
            actionTip = 'Verify the pack MRP and check if the cashier or supplier rate changed.';
            break;
        }
        case 'medicine_demand_anomaly': {
            const lowerTitle = String(finding.title || '').toLowerCase();
            const isDrop = lowerTitle.includes('drop');
            headline = prod
                ? (isDrop ? `Sudden sales drop: ${prod}` : `Sudden sales jump: ${prod}`)
                : (isDrop ? 'Sudden drop in medicine sales' : 'Sudden jump in medicine sales');
            summary = isDrop
                ? `Sales of ${prod ? `'${prod}'` : 'this medicine'} dropped sharply (${valueDisplay} vs normal ${expectedDisplay}).`
                : `Sales of ${prod ? `'${prod}'` : 'this medicine'} jumped sharply (${valueDisplay} vs normal ${expectedDisplay}).`;
            actionTip = isDrop
                ? 'Check if the medicine is out of stock on the shelf or if a nearby doctor changed prescriptions.'
                : 'Check remaining stock soon — seasonal demand may require an early reorder.';
            break;
        }
        case 'unusual_quantity': {
            headline = prod ? `Large quantity sold: ${prod}` : 'Large quantity in one bill';
            summary = `${valueDisplay} of ${prod ? `'${prod}'` : 'a medicine'} were sold in a single bill (normal: ${expectedDisplay}).`;
            actionTip = 'Check if this was a clinic/hospital order or a typing mistake in the quantity field.';
            break;
        }
        case 'margin_erosion': {
            headline = prod ? `Sold below cost: ${prod}` : 'Medicine sold below purchase cost';
            summary = `${prod ? `'${prod}'` : 'An item'} was sold for less than its purchase cost.`;
            actionTip = 'Check the selling rate, discount applied, and supplier purchase cost in POS.';
            break;
        }
        case 'expiry_anomaly': {
            headline = prod ? `Expiry alert: ${prod}` : 'Medicine near or past expiry';
            summary = stripTechnicalJargon(finding.description || finding.rule_reason || finding.explanation || 'Batch is close to or past expiry date.');
            actionTip = 'Move near-expiry packs to the front counter or arrange return with the distributor.';
            break;
        }
        default: {
            const fallbackDesc = finding.description || finding.rule_reason || finding.explanation || '';
            summary = fallbackDesc ? stripTechnicalJargon(fallbackDesc) : `Recorded ${valueDisplay} compared to normal ${expectedDisplay}.`;
            actionTip = 'Open this alert to review the related bill or stock entries.';
            break;
        }
    }

    return {
        category,
        categoryLabel,
        shortType,
        severityLabel,
        headline,
        summary,
        actionTip,
        referenceText,
        valueDisplay,
        expectedDisplay,
        rupeeImpact,
        triageLabel,
        isReviewed,
    };
}
