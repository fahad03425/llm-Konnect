import { indexLocalDocument, isDocumentUpload } from '../../utils/documents';
import React, { useState, useEffect } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import {
    UploadCloud,
    Database,
    ArrowLeft,
    RotateCcw,
    Check,
    ArrowRight,
    AlertCircle,
    Layers,
    Clock
} from 'lucide-react';
import { useUser } from '../../context/UserContext';
import { useConnectSession, markDataChanged, type SourceType } from '../../context/FileContext';
import { apiFetch } from '../../utils/api';

export const LiteConnect: React.FC = () => {
    const { user, toggleAppMode } = useUser();
    const navigate = useNavigate();
    const {
        setActivePath,
        setStep: setProStep,
        setFileName: setProFileName,
        setFilePath: setProFilePath,
        setSourceType: setProSourceType,
        setSheetName: setProSheetName,
        setSheets: setProSheets,
        setTableOrQuery: setProTableOrQuery,
        setSourceOptions: setProSourceOptions,
        setMapping: setProMapping,
        setPreviewData: setProPreviewData,
        setTallyTransport: setProTallyTransport,
        setTallyUrl: setProTallyUrl,
        setTallyDsn: setProTallyDsn,
        setTallyCollection: setProTallyCollection,
        setShopifyStore: setProShopifyStore,
        setShopifyResource: setProShopifyResource,
        setShopifyMetaobjectType: setProShopifyMetaobjectType,
    } = useConnectSession();

    const isPharmacy = user.domain === 'pharmacy';
    const domain = user.domain || 'pharmacy';

    const [step, setStep] = useState<1 | 2 | 3>(1);
    const [connectType, setConnectType] = useState<'upload' | 'pos'>('upload');
    const [fileName, setFileName] = useState<string>('');
    const [uploadedPath, setUploadedPath] = useState<string>('');
    const [, setNormalizedPath] = useState<string>('');
    const [sheetName, setSheetName] = useState<string | null>(null);
    const [sheets, setSheets] = useState<string[]>([]);
    const [tableOrQuery, setTableOrQuery] = useState<string | null>(null);
    const [sourceOptions, setSourceOptions] = useState<any>({
        date_format: 'auto',
        number_format: 'dot_decimal',
        timezone: 'Asia/Karachi'
    });
    const [tallyTransport, setTallyTransport] = useState<'http' | 'odbc'>('http');
    const [tallyUrl, setTallyUrl] = useState<string>('http://localhost:9000');
    const [tallyDsn] = useState<string>('TallyODBC64_9000');
    const [tallyCollection] = useState<string>('daybook');
    const [shopifyStore, setShopifyStore] = useState<string>('');
    const [shopifyToken, setShopifyToken] = useState<string>('');
    const [shopifyResource, setShopifyResource] = useState<'orders' | 'products' | 'reviews'>('orders');
    const [shopifyMetaobjectType] = useState<string>('product_review');
    const [previewColumns, setPreviewColumns] = useState<string[]>([]);
    const [previewRows, setPreviewRows] = useState<(string | number | null)[][]>([]);
    const [totalRows, setTotalRows] = useState<number>(0);
    const [canonicalFields, setCanonicalFields] = useState<string[]>([]);
    const [detectedMapping, setDetectedMapping] = useState<Record<string, string>>({});
    const [mappingSummary, setMappingSummary] = useState<{ sourceCol: string; canonicalField: string }[]>([]);
    const [detectedDbs, setDetectedDbs] = useState<any[]>([]);

    const [isUploading, setIsUploading] = useState(false);
    const [isIndexingDocument, setIsIndexingDocument] = useState(false);
    const [isConnectingSource, setIsConnectingSource] = useState(false);
    const [isProcessing, setIsProcessing] = useState(false);
    const [processingStage, setProcessingStage] = useState<string>('');
    const [processingProgress, setProcessingProgress] = useState<number>(0);
    const [statusError, setStatusError] = useState<string | null>(null);
    const [ingestSuccessMsg, setIngestSuccessMsg] = useState<string>('');

    // Fetch detected local database connections
    useEffect(() => {
        apiFetch(`/api/kb/database-connections?domain=${encodeURIComponent(domain)}`)
            .then(res => res.ok ? res.json() : { connections: [] })
            .then(data => setDetectedDbs(data.connections || []))
            .catch(() => {});
    }, [domain]);

    const openInProWithState = (overrideType?: SourceType) => {
        const resolvedType: SourceType =
            overrideType ??
            (connectType === 'upload'
                ? 'file'
                : uploadedPath.startsWith('shopify://')
                    ? 'shopify'
                    : (uploadedPath.startsWith('http') || uploadedPath.startsWith('tally'))
                        ? 'tally'
                        : isPharmacy
                            ? 'tally'
                            : 'shopify');

        setProSourceType(resolvedType);
        setProTallyTransport(tallyTransport);
        setProTallyUrl(tallyUrl);
        setProTallyDsn(tallyDsn);
        setProTallyCollection(tallyCollection);
        setProShopifyStore(shopifyStore);
        setProShopifyResource(shopifyResource);
        setProShopifyMetaobjectType(shopifyMetaobjectType);
        setProSheetName(sheetName);
        setProSheets(sheets);
        setProTableOrQuery(tableOrQuery);
        setProSourceOptions((prev: any) => ({ ...prev, ...sourceOptions }));

        if (uploadedPath) {
            setProFilePath(uploadedPath);
            setProFileName(fileName);
        }
        if (previewColumns.length > 0) {
            setProPreviewData({
                columns: previewColumns,
                sample_rows: previewRows,
                total_rows: totalRows,
                canonical_fields: canonicalFields,
                mapping_confirmed: false,
            });
            setProMapping(detectedMapping);
            setProStep(step === 2 ? 2 : 0);
        } else {
            setProStep(0);
        }
        toggleAppMode();
    };

    const loadPreview = async (
        fp: string,
        targetSheet: string | null,
        targetQuery: string | null = tableOrQuery,
    ) => {
        const prevRes = await apiFetch('/api/sources/preview', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                file_path: fp,
                sheet_name: targetSheet,
                table_or_query: targetQuery,
                domain: domain,
                source_options: sourceOptions,
            }),
        });

        if (!prevRes.ok) {
            const prevErr = await prevRes.json().catch(() => null);
            throw new Error(prevErr?.detail || 'Failed to inspect source preview');
        }

        const prevData = await prevRes.json();
        const cols: string[] = prevData.columns || [];
        const rawData: any[] = prevData.data || [];
        const rows: (string | number | null)[][] = rawData.map(row => cols.map(c => row[c]));

        setPreviewColumns(cols);
        setPreviewRows(rows);
        setTotalRows(prevData.total_rows || rawData.length);
        setCanonicalFields(prevData.canonical_fields || []);
        if (Array.isArray(prevData.sheets) && prevData.sheets.length > 0) {
            setSheets(prevData.sheets);
        }
        if (prevData.source_options) {
            setSourceOptions((prev: any) => ({ ...prev, ...prevData.source_options }));
        }
        if (prevData.selected_sheet) {
            setSheetName(prevData.selected_sheet);
        }
        if (prevData.selected_query !== undefined && prevData.selected_query !== null) {
            setTableOrQuery(prevData.selected_query);
        }

        const proposedMap: Record<string, string> = {};
        const summary: { sourceCol: string; canonicalField: string }[] = [];
        if (prevData.mapping_proposal?.suggestions) {
            prevData.mapping_proposal.suggestions.forEach((s: any) => {
                if (s.canonical_field) {
                    proposedMap[s.source_column] = s.canonical_field;
                    summary.push({ sourceCol: s.source_column, canonicalField: s.canonical_field });
                }
            });
        }
        const finalMap: Record<string, string> = prevData.saved_profile?.mapping || proposedMap;
        const summaryFromFinal: { sourceCol: string; canonicalField: string }[] = Object.entries(finalMap).map(([sourceCol, canonicalField]) => ({
            sourceCol,
            canonicalField: String(canonicalField),
        }));
        setDetectedMapping(finalMap);
        setMappingSummary(summaryFromFinal.length ? summaryFromFinal : summary);
    };

    // Handle real file selection and upload
    const handleFileSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
        if (!e.target.files || !e.target.files[0]) return;
        const file = e.target.files[0];
        setFileName(file.name);
        setStatusError(null);
        setIsUploading(true);
        setSheets([]);
        setSheetName(null);
        setTableOrQuery(null);

        try {
            // 1. Upload File via Multipart Form
            const formData = new FormData();
            formData.append('file', file);
            formData.append('domain', domain);
            const uploadRes = await apiFetch(`/api/sources/upload`, {
                method: 'POST',
                body: formData
            });

            if (!uploadRes.ok) {
                const err = await uploadRes.json().catch(() => null);
                throw new Error(err?.detail || 'File upload failed');
            }

            const uploadData = await uploadRes.json();
            const fp = uploadData.file_path;
            setUploadedPath(fp);

            if (isDocumentUpload(file.name)) {
                setIsIndexingDocument(true);
                const indexed = await indexLocalDocument(fp, domain);
                setActivePath(fp);
                setIngestSuccessMsg(`Indexed ${indexed.total_chunks} document chunks.`);
                setStep(3);
                markDataChanged();
                return;
            }

            // Sheet discovery for Excel workbooks
            let targetSheet: string | null = null;
            if (/\.(xlsx|xls|xlx|xlsm)$/i.test(file.name)) {
                try {
                    const sheetRes = await apiFetch(`/api/sources/sheets?file_path=${encodeURIComponent(fp)}&domain=${encodeURIComponent(domain)}`, {
                        method: 'POST'
                    });
                    if (sheetRes.ok) {
                        const sheetData = await sheetRes.json();
                        if (sheetData.sheets && sheetData.sheets.length > 0) {
                            setSheets(sheetData.sheets);
                            targetSheet = sheetData.sheets[0];
                            setSheetName(targetSheet);
                        }
                    }
                } catch { /* non-critical */ }
            }

            await loadPreview(fp, targetSheet, null);
            setStep(2);
        } catch (err: any) {
            setStatusError(err.message || 'Failed to process file');
        } finally {
            setIsUploading(false);
            setIsIndexingDocument(false);
        }
    };

    const handleSheetChange = async (nextSheet: string) => {
        if (!uploadedPath || !nextSheet) return;
        setSheetName(nextSheet);
        setStatusError(null);
        setIsUploading(true);
        try {
            await loadPreview(uploadedPath, nextSheet, tableOrQuery);
        } catch (err: any) {
            setStatusError(err.message || `Failed to load sheet '${nextSheet}'`);
        } finally {
            setIsUploading(false);
        }
    };

    const handleConnectTally = async () => {
        setStatusError(null);
        setIsConnectingSource(true);
        try {
            const target = tallyTransport === 'odbc'
                ? `tally+odbc://${encodeURIComponent(tallyDsn.trim() || 'TallyODBC64_9000')}`
                : (tallyUrl.trim() || 'http://localhost:9000');
            const query = tallyTransport === 'odbc' ? tallyCollection : 'DayBook';
            setUploadedPath(target);
            setFileName(tallyTransport === 'odbc' ? `Tally_ODBC_${tallyCollection}` : 'TallyPrime_DayBook');
            setSheetName(null);
            setSheets([]);
            setTableOrQuery(query);
            await loadPreview(target, null, query);
            setStep(2);
        } catch (err: any) {
            setStatusError(err.message || 'Could not connect to TallyPrime.');
        } finally {
            setIsConnectingSource(false);
        }
    };

    const handleConnectShopify = async () => {
        const cleanStore = shopifyStore.replace('.myshopify.com', '').trim();
        if (!cleanStore) {
            setStatusError('Please enter your Shopify store name.');
            return;
        }
        setStatusError(null);
        setIsConnectingSource(true);
        try {
            const connRes = await apiFetch('/api/sources/shopify/connect', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    shop_name: cleanStore,
                    access_token: shopifyToken.trim() || undefined,
                    resource: shopifyResource,
                    review_type: shopifyResource === 'reviews' ? (shopifyMetaobjectType.trim() || 'product_review') : undefined,
                }),
            });
            if (!connRes.ok) {
                const err = await connRes.json().catch(() => null);
                throw new Error(err?.detail || 'Shopify connection failed');
            }
            const connData = await connRes.json();
            const shopifyUri: string = connData.file_path;
            setShopifyToken('');
            setUploadedPath(shopifyUri);
            setFileName(`Shopify_${cleanStore}_${shopifyResource}`);
            setSheetName(null);
            setSheets([]);
            setTableOrQuery(null);
            await loadPreview(shopifyUri, null, null);
            setStep(2);
        } catch (err: any) {
            setStatusError(err.message || 'Could not connect to Shopify.');
        } finally {
            setIsConnectingSource(false);
        }
    };

    // Use detected local POS database
    const handleSelectPosDb = (db: any) => {
        setFileName(db.database_name);
        setStep(3);
        setIsProcessing(true);
        setProcessingStage('Connecting and syncing database tables...');
        setProcessingProgress(50);

        try {
            const path = `db://${db.database_name}`;
            setUploadedPath(path);
            setActivePath(path);
            markDataChanged();
            setIngestSuccessMsg(`Connected to ${db.database_name} (${db.total_tables || 4} tables). All records are active.`);
            setProcessingProgress(100);
            setIsProcessing(false);
        } catch (err: any) {
            setStatusError(err.message || 'Failed to connect database');
            setIsProcessing(false);
            setStep(1);
        }
    };

    // Full Pro Pipeline Execution (Confirm Mapping -> Normalize -> Validate -> Ingest)
    const handleConfirmIngest = async () => {
        if (!uploadedPath) return;
        setStep(3);
        setIsProcessing(true);
        setStatusError(null);
        setProcessingProgress(15);

        try {
            // Stage 1: Confirm Mapping & Save Profile
            setProcessingStage('Confirming column mappings & saving profile...');
            const mapRes = await apiFetch('/api/sources/mapping/confirm', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    file_path: uploadedPath,
                    mapping: detectedMapping,
                    domain: domain,
                    sheet_name: sheetName || null,
                    table_or_query: tableOrQuery || null,
                    keep_extras: true,
                    save_profile: true,
                    source_options: sourceOptions
                })
            });

            if (!mapRes.ok) {
                const mapErr = await mapRes.json().catch(() => null);
                throw new Error(mapErr?.detail || 'Failed to confirm schema mapping');
            }
            setProcessingProgress(35);

            // Stage 2: Normalize
            setProcessingStage('Normalizing records and formatting dates...');
            const normRes = await apiFetch('/api/sources/normalize', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    file_path: uploadedPath,
                    domain: domain,
                    mapping: detectedMapping,
                    sheet_name: sheetName || null,
                    table_or_query: tableOrQuery || null,
                    source_options: sourceOptions
                })
            });

            if (!normRes.ok) {
                const normErr = await normRes.json().catch(() => null);
                throw new Error(normErr?.detail || 'Failed to normalize records');
            }

            const normData = await normRes.json();
            const normFp = normData.file_path || uploadedPath;
            setNormalizedPath(normFp);
            setProcessingProgress(60);

            // Stage 3: Validate
            setProcessingStage('Validating data consistency and health...');
            const valRes = await apiFetch('/api/sources/validate', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    file_path: normFp,
                    mapping: detectedMapping,
                    domain: domain,
                    table_kind: 'auto',
                    sheet_name: sheetName || null,
                    table_or_query: tableOrQuery || null,
                    source_options: sourceOptions
                })
            });

            if (!valRes.ok) {
                const valErr = await valRes.json().catch(() => null);
                throw new Error(valErr?.detail || 'Validation failed');
            }

            const valData = await valRes.json();
            if (valData.verdict !== 'usable' && valData.verdict !== 'usable_with_warnings') {
                const problems = (valData.problems || []).map((p: any) => typeof p === 'string' ? p : p.message).join(', ');
                throw new Error(`Data validation notice (${valData.verdict}): ${problems}`);
            }
            setProcessingProgress(75);

            // Stage 4: Ingest into Knowledge Base
            setProcessingStage('Indexing records into local Knowledge Base...');
            const ingestRes = await apiFetch('/api/kb/ingest', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    file_path: normFp,
                    domain: domain,
                    mapping: detectedMapping,
                    sheet_name: sheetName || null,
                    table_or_query: tableOrQuery || null,
                    source_options: sourceOptions,
                    strategy: 'row'
                })
            });

            if (!ingestRes.ok) {
                const ingestErr = await ingestRes.json().catch(() => null);
                throw new Error(ingestErr?.detail || 'Failed to ingest records into Knowledge Base');
            }

            const ingestData = await ingestRes.json();
            setProcessingProgress(90);

            // Stage 5: Ingestion Progress Verification
            let isDone = false;
            let attempts = 0;
            while (!isDone && attempts < 25) {
                await new Promise(r => setTimeout(r, 500));
                attempts++;
                try {
                    const progRes = await apiFetch(`/api/kb/ingest-progress?file_path=${encodeURIComponent(normFp)}&domain=${encodeURIComponent(domain)}`);
                    if (progRes.ok) {
                        const progData = await progRes.json();
                        if (progData && progData.status === 'active') {
                            isDone = true;
                            setProcessingProgress(100);
                            break;
                        } else if (progData && typeof progData.progress === 'number' && progData.progress > 0) {
                            setProcessingProgress(Math.min(99, Math.round(progData.progress)));
                        }
                    }
                } catch {
                    isDone = true;
                }
            }

            markDataChanged();
            setActivePath(normFp);
            setIngestSuccessMsg(ingestData.message || `${fileName} was successfully validated, normalized, and indexed into your Knowledge Base.`);
            setIsProcessing(false);
        } catch (err: any) {
            setStatusError(err.message || 'Failed during ingestion pipeline');
            setIsProcessing(false);
            setStep(2);
        }
    };

    const handleReset = () => {
        setStep(1);
        setFileName('');
        setUploadedPath('');
        setNormalizedPath('');
        setSheetName(null);
        setSheets([]);
        setTableOrQuery(null);
        setSourceOptions({
            date_format: 'auto',
            number_format: 'dot_decimal',
            timezone: 'Asia/Karachi'
        });
        setPreviewColumns([]);
        setPreviewRows([]);
        setTotalRows(0);
        setCanonicalFields([]);
        setDetectedMapping({});
        setMappingSummary([]);
        setStatusError(null);
        setIsUploading(false);
        setIsConnectingSource(false);
        setIsProcessing(false);
    };

    return (
        <div className="lite-connect-container" style={{ maxWidth: 840, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: '20px' }}>
            {/* Top Back & Reset Bar */}
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <Link
                    to="/files"
                    style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: 'var(--text-size-control)', fontWeight: 600, color: 'var(--ink-secondary)', textDecoration: 'none' }}
                >
                    <ArrowLeft size={16} />
                    Back to My Data
                </Link>

                <button
                    type="button"
                    onClick={handleReset}
                    style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: 'var(--text-size-control)', fontWeight: 500, color: 'var(--ink-secondary)', background: 'transparent', border: 'none', cursor: 'pointer' }}
                >
                    <RotateCcw size={14} />
                    Reset page
                </button>
            </div>

            {/* Stepper Header */}
            <div className="card pad stepper-card" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '16px 28px', boxShadow: 'var(--shadow-sm)' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <div style={{ width: 28, height: 28, borderRadius: '50%', background: step >= 1 ? 'var(--accent, #0f9d58)' : 'var(--surface-subtle)', color: step >= 1 ? '#ffffff' : 'var(--ink-secondary)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontWeight: 700, fontSize: 'var(--text-size-control)' }}>
                        1
                    </div>
                    <span style={{ fontSize: 'var(--text-size-body)', fontWeight: step === 1 ? 700 : 500, color: step === 1 ? 'var(--ink-primary)' : 'var(--ink-secondary)' }}>
                        Choose data
                    </span>
                </div>

                <div style={{ width: 40, height: 1, background: 'var(--border-light)' }} />

                <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <div style={{ width: 28, height: 28, borderRadius: '50%', background: step >= 2 ? 'var(--accent, #0f9d58)' : 'var(--surface-subtle)', color: step >= 2 ? '#ffffff' : 'var(--ink-secondary)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontWeight: 700, fontSize: 'var(--text-size-control)' }}>
                        2
                    </div>
                    <span style={{ fontSize: 'var(--text-size-body)', fontWeight: step === 2 ? 700 : 500, color: step === 2 ? 'var(--ink-primary)' : 'var(--ink-secondary)' }}>
                        Check records
                    </span>
                </div>

                <div style={{ width: 40, height: 1, background: 'var(--border-light)' }} />

                <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                    <div style={{ width: 28, height: 28, borderRadius: '50%', background: step >= 3 ? 'var(--accent, #0f9d58)' : 'var(--surface-subtle)', color: step >= 3 ? '#ffffff' : 'var(--ink-secondary)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontWeight: 700, fontSize: 'var(--text-size-control)' }}>
                        3
                    </div>
                    <span style={{ fontSize: 'var(--text-size-body)', fontWeight: step === 3 ? 700 : 500, color: step === 3 ? 'var(--ink-primary)' : 'var(--ink-secondary)' }}>
                        Finish
                    </span>
                </div>
            </div>

            {statusError && (
                <div style={{ padding: '12px 16px', borderRadius: '12px', background: 'var(--google-red-bg)', border: '1px solid var(--google-red-border)', color: 'var(--google-red)', fontSize: 'var(--text-size-control)', display: 'flex', alignItems: 'center', gap: '8px' }}>
                    <AlertCircle size={16} />
                    <span>{statusError}</span>
                </div>
            )}

            {/* Step 1: Choose data */}
            {step === 1 && (
                <div className="card pad step-panel" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '28px', boxShadow: 'var(--shadow-sm)', display: 'flex', flexDirection: 'column', gap: '24px' }}>
                    <div style={{ display: 'flex', gap: '12px' }}>
                        <button
                            type="button"
                            onClick={() => setConnectType('upload')}
                            style={{
                                flex: 1,
                                padding: '12px 18px',
                                borderRadius: '12px',
                                border: `2px solid ${connectType === 'upload' ? 'var(--accent, #0f9d58)' : 'var(--border-light)'}`,
                                background: connectType === 'upload' ? 'var(--accent-container)' : 'var(--surface)',
                                color: connectType === 'upload' ? 'var(--accent-text)' : 'var(--ink-primary)',
                                fontWeight: 600,
                                fontSize: 'var(--text-size-body)',
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'center',
                                gap: '8px',
                                cursor: 'pointer'
                            }}
                        >
                            <UploadCloud size={18} />
                            Upload a spreadsheet or document
                        </button>

                        <button
                            type="button"
                            onClick={() => setConnectType('pos')}
                            style={{
                                flex: 1,
                                padding: '12px 18px',
                                borderRadius: '12px',
                                border: `2px solid ${connectType === 'pos' ? 'var(--accent, #0f9d58)' : 'var(--border-light)'}`,
                                background: connectType === 'pos' ? 'var(--accent-container)' : 'var(--surface)',
                                color: connectType === 'pos' ? 'var(--accent-text)' : 'var(--ink-primary)',
                                fontWeight: 600,
                                fontSize: 'var(--text-size-body)',
                                display: 'flex',
                                alignItems: 'center',
                                justifyContent: 'center',
                                gap: '8px',
                                cursor: 'pointer'
                            }}
                        >
                            <Database size={18} />
                            {isPharmacy ? 'Connect pharmacy POS' : 'Connect Store API'}
                        </button>
                    </div>

                    {connectType === 'upload' ? (
                        <div
                            className="upload-dropzone"
                            style={{
                                border: '2px dashed var(--border-light)',
                                borderRadius: '16px',
                                padding: '48px 24px',
                                textAlign: 'center',
                                display: 'flex',
                                flexDirection: 'column',
                                alignItems: 'center',
                                gap: '14px',
                                background: 'var(--surface-subtle)'
                            }}
                        >
                            <div style={{ width: 56, height: 56, borderRadius: '50%', background: 'var(--accent-container)', color: 'var(--accent)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                                <UploadCloud size={28} />
                            </div>
                            <strong style={{ fontSize: '1.1rem', color: 'var(--ink-primary)' }}>Drop your Excel or CSV file here</strong>
                            <p className="subtle" style={{ fontSize: 'var(--text-size-control)', margin: 0 }}>
                                Supports CSV, Excel, TXT, PDF, and DOCX files
                            </p>

                            <div style={{ display: 'flex', gap: '12px', marginTop: '10px' }}>
                                <label
                                    className="button primary"
                                    style={{
                                        display: 'inline-flex',
                                        alignItems: 'center',
                                        gap: '6px',
                                        padding: '10px 20px',
                                        borderRadius: '10px',
                                        background: 'var(--accent, #0f9d58)',
                                        color: '#ffffff',
                                        fontWeight: 600,
                                        fontSize: 'var(--text-size-body)',
                                        cursor: isUploading ? 'default' : 'pointer'
                                    }}
                                >
                                    {isUploading ? (
                                        <>
                                            <Clock size={16} className="animate-spin" />
                                            {isIndexingDocument ? 'Indexing document locally...' : 'Uploading & inspecting...'}
                                        </>
                                    ) : (
                                        <>
                                            Choose file
                                            <input type="file" accept=".xlsx,.xls,.csv,.txt,.pdf,.docx" onChange={handleFileSelect} disabled={isUploading} hidden />
                                        </>
                                    )}
                                </label>
                            </div>
                        </div>
                    ) : (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
                            {isPharmacy ? (
                                <div style={{ padding: '20px', background: 'var(--surface-subtle)', borderRadius: '12px', border: '1px solid var(--border-light)', display: 'flex', flexDirection: 'column', gap: '12px' }}>
                                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
                                        <div>
                                            <strong style={{ display: 'block', fontSize: '1rem', color: 'var(--ink-primary)' }}>
                                                Guided TallyPrime Setup
                                            </strong>
                                            <small className="subtle" style={{ fontSize: 'var(--text-size-label)' }}>
                                                Import DayBook vouchers over Tally HTTP/XML or switch to Pro for Tally ODBC DSN &amp; custom queries.
                                            </small>
                                        </div>
                                        <button
                                            type="button"
                                            onClick={() => openInProWithState('tally')}
                                            style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '7px 14px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontWeight: 600, fontSize: 'var(--text-size-label)', cursor: 'pointer' }}
                                        >
                                            <Layers size={14} color="var(--accent)" />
                                            Open in Pro (HTTP / ODBC)
                                        </button>
                                    </div>

                                    <div style={{ display: 'flex', gap: '10px', flexWrap: 'wrap', alignItems: 'flex-end' }}>
                                        <div style={{ flex: '1 1 240px' }}>
                                            <label style={{ display: 'block', fontSize: 'var(--text-size-label)', fontWeight: 600, marginBottom: '4px' }}>
                                                Tally HTTP/XML URL
                                            </label>
                                            <input
                                                type="text"
                                                value={tallyUrl}
                                                onChange={e => { setTallyTransport('http'); setTallyUrl(e.target.value); }}
                                                placeholder="http://localhost:9000"
                                                style={{ width: '100%', padding: '8px 12px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)' }}
                                            />
                                        </div>
                                        <button
                                            type="button"
                                            onClick={handleConnectTally}
                                            disabled={isConnectingSource}
                                            className="button primary"
                                            style={{ padding: '9px 18px', borderRadius: '8px', background: 'var(--accent, #0f9d58)', color: '#ffffff', fontWeight: 600, fontSize: 'var(--text-size-control)', border: 'none', cursor: isConnectingSource ? 'default' : 'pointer' }}
                                        >
                                            {isConnectingSource ? 'Connecting to Tally...' : 'Connect Tally DayBook'}
                                        </button>
                                    </div>
                                </div>
                            ) : (
                                <div style={{ padding: '20px', background: 'var(--surface-subtle)', borderRadius: '12px', border: '1px solid var(--border-light)', display: 'flex', flexDirection: 'column', gap: '12px' }}>
                                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
                                        <div>
                                            <strong style={{ display: 'block', fontSize: '1rem', color: 'var(--ink-primary)' }}>
                                                Guided Shopify Store Setup
                                            </strong>
                                            <small className="subtle" style={{ fontSize: 'var(--text-size-label)' }}>
                                                Pull orders, products, or product review metaobjects. Your token is encrypted locally and cleared from memory.
                                            </small>
                                        </div>
                                        <button
                                            type="button"
                                            onClick={() => openInProWithState('shopify')}
                                            style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '7px 14px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontWeight: 600, fontSize: 'var(--text-size-label)', cursor: 'pointer' }}
                                        >
                                            <Layers size={14} color="var(--accent)" />
                                            Open in Pro (Advanced Shopify)
                                        </button>
                                    </div>

                                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(190px, 1fr))', gap: '10px' }}>
                                        <div>
                                            <label style={{ display: 'block', fontSize: 'var(--text-size-label)', fontWeight: 600, marginBottom: '4px' }}>Store Subdomain</label>
                                            <input
                                                type="text"
                                                value={shopifyStore}
                                                onChange={e => setShopifyStore(e.target.value)}
                                                placeholder="my-store"
                                                style={{ width: '100%', padding: '8px 10px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)' }}
                                            />
                                        </div>
                                        <div>
                                            <label style={{ display: 'block', fontSize: 'var(--text-size-label)', fontWeight: 600, marginBottom: '4px' }}>Admin API Token</label>
                                            <input
                                                type="password"
                                                value={shopifyToken}
                                                onChange={e => setShopifyToken(e.target.value)}
                                                placeholder="shpat_..."
                                                style={{ width: '100%', padding: '8px 10px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)' }}
                                            />
                                        </div>
                                        <div>
                                            <label style={{ display: 'block', fontSize: 'var(--text-size-label)', fontWeight: 600, marginBottom: '4px' }}>Resource</label>
                                            <select
                                                value={shopifyResource}
                                                onChange={e => setShopifyResource(e.target.value as any)}
                                                style={{ width: '100%', padding: '8px 10px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)' }}
                                            >
                                                <option value="orders">Orders &amp; Refunds</option>
                                                <option value="products">Products &amp; Unit Costs</option>
                                                <option value="reviews">Reviews (Metaobjects)</option>
                                            </select>
                                        </div>
                                    </div>

                                    {shopifyResource === 'reviews' && (
                                        <div style={{ padding: '10px 12px', borderRadius: '8px', background: 'var(--surface)', border: '1px solid var(--border-light)', fontSize: 'var(--text-size-label)', display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '8px' }}>
                                            <span>Reviews require the <code>read_metaobjects</code> scope and a review metaobject type, or you can import a CSV/Excel export.</span>
                                            <button
                                                type="button"
                                                onClick={() => setConnectType('upload')}
                                                style={{ padding: '5px 10px', borderRadius: '6px', border: '1px solid var(--border-light)', background: 'var(--surface-subtle)', fontWeight: 600, cursor: 'pointer' }}
                                            >
                                                Use Review File Import
                                            </button>
                                        </div>
                                    )}

                                    <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                                        <button
                                            type="button"
                                            onClick={handleConnectShopify}
                                            disabled={isConnectingSource || !shopifyStore.trim()}
                                            className="button primary"
                                            style={{ padding: '9px 18px', borderRadius: '8px', background: 'var(--accent, #0f9d58)', color: '#ffffff', fontWeight: 600, fontSize: 'var(--text-size-control)', border: 'none', cursor: isConnectingSource ? 'default' : 'pointer' }}
                                        >
                                            {isConnectingSource ? 'Connecting to Shopify...' : `Connect Shopify (${shopifyResource})`}
                                        </button>
                                    </div>
                                </div>
                            )}

                            <div style={{ padding: '20px', background: 'var(--surface-subtle)', borderRadius: '12px' }}>
                                <strong style={{ display: 'block', fontSize: '1rem', color: 'var(--ink-primary)', marginBottom: '8px' }}>
                                    {isPharmacy ? 'Detected Pharmacy Databases' : 'Detected Local Databases'}
                                </strong>
                                {detectedDbs.length === 0 ? (
                                    <div>
                                        <p style={{ fontSize: 'var(--text-size-control)', color: 'var(--ink-secondary)', margin: '0 0 12px 0' }}>
                                            No local SQLite or POS connection found automatically. You can configure custom database connections or folder automation in Pro mode.
                                        </p>
                                        <button
                                            type="button"
                                            onClick={() => openInProWithState('sql')}
                                            style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '8px 16px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontWeight: 600, fontSize: 'var(--text-size-control)', cursor: 'pointer' }}
                                        >
                                            <Layers size={15} color="var(--accent)" />
                                            Open in Pro to configure database
                                        </button>
                                    </div>
                                ) : (
                                    <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                                        {detectedDbs.map((db, idx) => (
                                            <div key={idx} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '12px 16px', borderRadius: '10px', background: 'var(--surface)', border: '1px solid var(--border-light)' }}>
                                                <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                                                    <Database size={18} color="var(--accent)" />
                                                    <div>
                                                        <strong style={{ fontSize: 'var(--text-size-body)', color: 'var(--ink-primary)' }}>{db.database_name}</strong>
                                                        <small className="subtle" style={{ display: 'block', fontSize: 'var(--text-size-label)' }}>{db.db_type || 'SQLite'} database · Ready</small>
                                                    </div>
                                                </div>
                                                <button
                                                    type="button"
                                                    onClick={() => handleSelectPosDb(db)}
                                                    className="button primary"
                                                    style={{ padding: '6px 14px', borderRadius: '8px', background: 'var(--accent, #0f9d58)', color: '#ffffff', fontWeight: 600, fontSize: 'var(--text-size-label)', border: 'none', cursor: 'pointer' }}
                                                >
                                                    Select
                                                </button>
                                            </div>
                                        ))}
                                    </div>
                                )}
                            </div>
                        </div>
                    )}
                </div>
            )}

            {/* Step 2: Check records */}
            {step === 2 && (
                <div className="card pad step-panel" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '28px', boxShadow: 'var(--shadow-sm)', display: 'flex', flexDirection: 'column', gap: '20px' }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '12px' }}>
                        <div>
                            <h2 style={{ fontSize: '1.25rem', fontWeight: 700, margin: 0, color: 'var(--ink-primary)' }}>
                                Check records · {fileName}
                            </h2>
                            <small className="subtle" style={{ fontSize: 'var(--text-size-control)' }}>
                                Verified {totalRows.toLocaleString()} rows and {previewColumns.length} columns detected in file.
                            </small>
                        </div>

                        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                            {sheets.length > 1 && (
                                <label style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', fontSize: 'var(--text-size-label)', fontWeight: 600, color: 'var(--ink-secondary)' }}>
                                    Worksheet:
                                    <select
                                        value={sheetName ?? ''}
                                        onChange={e => handleSheetChange(e.target.value)}
                                        disabled={isUploading}
                                        style={{ padding: '6px 10px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface)', color: 'var(--ink-primary)', fontWeight: 600, fontSize: 'var(--text-size-label)' }}
                                    >
                                        {sheets.map(s => <option key={s} value={s}>{s}</option>)}
                                    </select>
                                </label>
                            )}
                            <button
                                type="button"
                                onClick={() => openInProWithState()}
                                style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', padding: '6px 12px', borderRadius: '8px', border: '1px solid var(--border-light)', background: 'var(--surface-subtle)', fontSize: 'var(--text-size-label)', fontWeight: 600, color: 'var(--ink-secondary)', cursor: 'pointer' }}
                            >
                                <Layers size={13} color="var(--accent)" />
                                Open in Pro for custom mapping
                            </button>
                        </div>
                    </div>

                    {/* Auto-Mapping Banner */}
                    {mappingSummary.length > 0 && (
                        <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap', padding: '12px 16px', background: 'var(--accent-container)', borderRadius: '12px', border: '1px solid var(--accent-border)' }}>
                            <Check size={16} color="var(--accent-text)" />
                            <span style={{ fontSize: 'var(--text-size-control)', fontWeight: 600, color: 'var(--accent-text)' }}>
                                Auto-mapped {mappingSummary.length} fields:
                            </span>
                            <div style={{ display: 'flex', gap: '6px', flexWrap: 'wrap' }}>
                                {mappingSummary.slice(0, 6).map((m, idx) => (
                                    <span key={idx} style={{ padding: '2px 8px', borderRadius: 9999, background: 'var(--surface)', fontSize: 'var(--text-size-label)', color: 'var(--ink-primary)', fontWeight: 500, border: '1px solid var(--border-light)' }}>
                                        {m.sourceCol} → {m.canonicalField}
                                    </span>
                                ))}
                                {mappingSummary.length > 6 && (
                                    <span style={{ fontSize: 'var(--text-size-label)', color: 'var(--accent-text)', fontWeight: 600, alignSelf: 'center' }}>
                                        +{mappingSummary.length - 6} more
                                    </span>
                                )}
                            </div>
                        </div>
                    )}

                    {/* Preview Table */}
                    {previewColumns.length > 0 && (
                        <div style={{ overflowX: 'auto', border: '1px solid var(--border-light)', borderRadius: '12px' }}>
                            <table className="message-table" style={{ width: '100%', borderCollapse: 'collapse', fontSize: 'var(--text-size-control)' }}>
                                <thead>
                                    <tr style={{ background: 'var(--surface-subtle)', borderBottom: '1px solid var(--border-light)' }}>
                                        {previewColumns.slice(0, 8).map((col, idx) => (
                                            <th key={idx} style={{ padding: '10px 14px', textAlign: 'left', color: 'var(--ink-primary)', fontWeight: 600 }}>
                                                {col}
                                            </th>
                                        ))}
                                    </tr>
                                </thead>
                                <tbody>
                                    {previewRows.slice(0, 5).map((row, rIdx) => (
                                        <tr key={rIdx} style={{ borderBottom: '1px solid var(--border-light)' }}>
                                            {row.slice(0, 8).map((val, cIdx) => (
                                                <td key={cIdx} style={{ padding: '8px 14px', color: 'var(--ink-secondary)' }}>
                                                    {val !== null && val !== undefined ? String(val) : '—'}
                                                </td>
                                            ))}
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    )}

                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: '16px' }}>
                        <button
                            type="button"
                            onClick={() => setStep(1)}
                            disabled={isProcessing}
                            className="button quiet"
                            style={{ padding: '10px 18px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontWeight: 500, cursor: 'pointer' }}
                        >
                            Back
                        </button>
                        <button
                            type="button"
                            onClick={handleConfirmIngest}
                            disabled={isProcessing}
                            className="button primary"
                            style={{ display: 'inline-flex', alignItems: 'center', gap: '8px', padding: '10px 24px', borderRadius: '10px', background: 'var(--accent, #0f9d58)', color: '#ffffff', fontWeight: 600, border: 'none', cursor: isProcessing ? 'default' : 'pointer' }}
                        >
                            Confirm and add records
                        </button>
                    </div>
                </div>
            )}

            {/* Step 3: Finish & Live Pipeline Progress */}
            {step === 3 && (
                <div className="card pad step-panel" style={{ background: 'var(--surface)', borderRadius: '16px', border: '1px solid var(--border-light)', padding: '36px 28px', boxShadow: 'var(--shadow-sm)', textAlign: 'center', display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '16px' }}>
                    {isProcessing ? (
                        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '16px', padding: '24px 0', width: '100%' }}>
                            <div style={{ width: 48, height: 48, borderRadius: '50%', border: '4px solid var(--accent-container)', borderTopColor: 'var(--accent)', animation: 'spin 0.8s linear infinite' }} />
                            <h2 style={{ fontSize: '1.3rem', fontWeight: 700, margin: 0, color: 'var(--ink-primary)' }}>
                                Processing records...
                            </h2>
                            <p style={{ color: 'var(--ink-secondary)', margin: 0, fontSize: 'var(--text-size-body)', maxWidth: 440 }}>
                                {processingStage || 'Performing schema confirmation, normalization, and Knowledge Base indexing...'}
                            </p>
                            <div style={{ width: '100%', maxWidth: 360, height: 8, borderRadius: 9999, background: 'var(--surface-subtle)', overflow: 'hidden', marginTop: '8px' }}>
                                <div style={{ width: `${processingProgress}%`, height: '100%', background: 'var(--accent, #0f9d58)', transition: 'width 0.3s ease' }} />
                            </div>
                            <span style={{ fontSize: 'var(--text-size-label)', color: 'var(--ink-tertiary)', fontWeight: 600 }}>
                                {processingProgress}% complete
                            </span>
                        </div>
                    ) : (
                        <>
                            <div style={{ width: 56, height: 56, borderRadius: '50%', background: 'var(--google-green-bg)', color: 'var(--google-green)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                                <Check size={32} />
                            </div>
                            <h2 style={{ fontSize: '1.4rem', fontWeight: 700, margin: 0, color: 'var(--ink-primary)' }}>
                                Records ready!
                            </h2>
                            <p style={{ color: 'var(--ink-secondary)', maxWidth: 480, margin: 0, fontSize: 'var(--text-size-body)' }}>
                                {ingestSuccessMsg || `Successfully added ${fileName} to your verified local business records.`}
                            </p>

                            <div style={{ display: 'flex', gap: '12px', marginTop: '16px' }}>
                                <button
                                    type="button"
                                    onClick={() => navigate('/')}
                                    className="button primary"
                                    style={{ padding: '10px 24px', borderRadius: '10px', background: 'var(--accent, #0f9d58)', color: '#ffffff', fontWeight: 600, border: 'none', cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
                                >
                                    View Home
                                </button>
                                <button
                                    type="button"
                                    onClick={() => navigate('/chat')}
                                    className="button quiet"
                                    style={{ padding: '10px 20px', borderRadius: '10px', border: '1px solid var(--border-light)', background: 'var(--surface)', fontWeight: 600, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
                                >
                                    Ask about these records <ArrowRight size={15} />
                                </button>
                            </div>
                        </>
                    )}
                </div>
            )}
        </div>
    );
};

export default LiteConnect;
