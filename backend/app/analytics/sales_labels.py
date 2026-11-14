"""Resolve recorded sales labels, never infer canonical/cross-catalog identity."""
import hashlib,json,re,unicodedata


def normal(value):
    return ' '.join(unicodedata.normalize('NFC',value).casefold().split()) if isinstance(value,str) else ''


def tokens(value):return re.findall(r'[^\W\d_]+|\d+(?:\.\d+)?',normal(value),re.UNICODE)


def _stable_evidence(evidence):
    keys={'adapter','database','bindings','mapping_signature','selected_sheet','source_options'}
    out={k:v for k,v in evidence.items() if k in keys}
    if evidence.get('analytics_review'):
        out['schema_signature']=evidence['analytics_review'].get('schema_signature')
        out['grains']=evidence['analytics_review'].get('grains')
    if isinstance(evidence.get('sources'),dict):out['sources']={k:_stable_evidence(v) for k,v in evidence['sources'].items()}
    return out


def scope_key(dataset):
    return hashlib.sha256(json.dumps(_stable_evidence(dataset.evidence),sort_keys=True,default=str).encode()).hexdigest()


def row_key(row,scope):
    # Code type and leading zeros, strength/form text, packaging and origin are
    # retained. Equal display labels do not establish equal product identity.
    descriptor=[scope,normal(row.get('name'))]
    for field in ['source_file','product_id','unit','sub_unit','pack_size']:
        value=row.get(field);descriptor.append([field,type(value).__name__,value])
    return hashlib.sha256(json.dumps(descriptor,default=str,ensure_ascii=False).encode()).hexdigest()


def resolve(plan,context,dataset,source,eligible):
    from app.analytics.capability_engine import clarify,unsupported
    scope=scope_key(dataset);groups={}
    for row in source:
        if not normal(row.get('name')):continue
        key=row_key(row,scope);group=groups.setdefault(key,dict(rows=[],names=set()))
        group['rows'].append(row);group['names'].add(row['name'])
    # Unknown names cannot be silently dropped to assert a complete named total.
    if any(not normal(r.get('name')) for r in eligible):
        return unsupported('complete recorded sales labels in the selected reporting period')
    selected=context.get('sales_label_selection')
    if selected is not None:
        if (not isinstance(selected,dict) or set(selected)!={'version','scope','key','names'} or selected.get('version')!=1
            or selected.get('scope')!=scope or selected.get('key') not in groups
            or selected.get('names')!=sorted(groups[selected['key']]['names'])):
            return dict(status='replan_required',reasons=['recorded_sales_label_or_mapping_changed'])
        group=groups[selected['key']]
        if context.get('sales_label_measure') not in {'amount','quantity'}:
            return clarify('sales_label_measure','Selected recorded label ka kaunsa hisaab chahiye? Yeh inventory identity ya price conversion nahin hai.',
                [('Recorded sales-line amount; source ke recorded adjustments ke mutabiq','amount'),
                 ('Recorded native quantities; units aur sub-items alag, conversion nahin','quantity')])
        return dict(keys={selected['key']},scope=scope,evidence=dict(version=1,mode='selected_source_recorded_sales_label',
            labels=sorted(group['names']),unit=group['rows'][0].get('unit'),pack_size=group['rows'][0].get('pack_size'),
            sub_unit=group['rows'][0].get('sub_unit'),recorded_product_id=group['rows'][0].get('product_id'),source_file=group['rows'][0].get('source_file'),
            selection_key=selected['key'],scope_key=scope,measure=context['sales_label_measure'],
            qualification='Matching recorded labels only; no canonical product ID, cross-catalog equivalence or unrecorded aliases inferred.'))
    query=context.get('sales_label_query') or context.get('product_query') or plan['filters'].get('product')
    if not isinstance(query,str) or not query.strip():return clarify('sales_label_selection','Kis recorded sales label ka hisaab chahiye? Naam ya exact recorded label dein.')
    exact=[(k,g) for k,g in groups.items() if normal(query) in {normal(n) for n in g['names']}]
    query_tokens=tokens(query)
    candidates=exact or [(k,g) for k,g in groups.items() if query_tokens and any(tokens(n)[:len(query_tokens)]==query_tokens for n in g['names'])]
    if not candidates and query_tokens:
        candidates=[(k,g) for k,g in groups.items() if any(set(query_tokens).issubset(set(tokens(n))) for n in g['names'])]
    if not candidates:return clarify('sales_label_selection','Selected sales records ke labels mein match nahin mila. Exact recorded naam dein; isay zero sales ya missing medicine ka proof nahin samjha gaya.')
    if len(candidates)>20:return clarify('sales_label_selection','Bohat se recorded label variants mile. Strength, form, packaging ya exact label specify karein.')
    options=[]
    for key,group in sorted(candidates,key=lambda item:(sorted(item[1]['names']),item[0])):
        row=group['rows'][0];name=sorted(group['names'])[0]
        description=name+' | unit '+str(row.get('unit','unmapped'))+' | pack '+str(row.get('pack_size','unmapped'))
        if row.get('product_id') is not None:description+=' | recorded code '+str(row['product_id'])
        description+=' | '+str(row.get('source_file','selected source'))
        options.append((description,dict(version=1,scope=scope,key=key,names=sorted(group['names']))))
    return clarify('sales_label_selection','Recorded sales label/variant select karein. Is selection se inventory ya cross-catalog link verify nahin hota.',options)
