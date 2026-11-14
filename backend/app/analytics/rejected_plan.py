"""Bounded, user-confirmed recovery. Invalid predictions never reach execution."""
import copy,re


def clarification(question,raw,validate):
    options=[]
    if (isinstance(raw,dict) and set(raw)=={'metric','operation','time','group','filters','scope','needs'}
        and raw.get('metric')=='unknown' and raw.get('scope')=='own'
        and isinstance(raw.get('needs'),list) and all(isinstance(n,str) for n in raw['needs'])):
        from app.analytics.request_contract import check
        outcome=check(question,raw,{},validate)
        if outcome and outcome.get('clarification',{}).get('options'):return outcome
    # A malformed number attached to an expiry predicate is ambiguous between
    # a row count and a horizon. Offer both meanings, never select one silently.
    if (isinstance(raw,dict) and set(raw)=={'metric','operation','time','group','filters','scope','needs'}
        and raw.get('metric')=='expiry_batches' and raw.get('operation')=='list'
        and raw.get('scope')=='own' and raw.get('time')=='now' and raw.get('group')==[]
        and isinstance(raw.get('filters'),dict) and isinstance(raw.get('needs'),list)):
        filters=raw['filters'];bad=[k for k in filters if re.fullmatch(r'expiry:(?:near|earliest|expired)',k)]
        if len(bad)==1 and not set(filters)-{'product','positive_stock','limit','distinct',bad[0]}:
            n=filters[bad[0]]
            if type(n) is int and 1<=n<=100:
                base=copy.deepcopy(raw);base['filters'].pop(bad[0])
                counts={int(next(g for g in m.groups() if g)) for m in re.finditer(r'\b(?:top|first)\s+(\d{1,3})\b|\b(\d{1,3})\s+batches\b',question,re.I)}
                if re.search(r'\b(?:next|agle|aglay|agly)\s+\d+\s+(?:days|din)\b',question,re.I):return generic(raw)
                if len(counts)>1:return generic(raw)
                existing=filters.get('limit');requested=next(iter(counts),existing)
                if existing is not None and requested!=existing:return generic(raw)
                if requested is not None and not 1<=requested<=100:return generic(raw)
                for mode in ['earliest','near']:
                    p=copy.deepcopy(base);p['filters']['expiry']=mode
                    if requested is not None:p['filters']['limit']=requested
                    if mode=='earliest':
                        if requested is not None and requested!=n:continue
                        p['filters']['limit']=n
                        label=f'Abhi stock mein sab se pehle expire honay walay {n} batches; {n} din ki window nahin'
                    else:
                        p['filters']['expiry_within_days']=n
                        label=f'Abhi stock mein aglay {n} din ke andar expire honay walay batches'
                        if requested is not None:label+=f'; maximum {requested} batches'
                    p['filters']['positive_stock']=True
                    if validate(p):options.append(dict(label=label,value=p))
    if len(options)>=2:
        return dict(status='clarify',reasons=['rejected_plan_requires_confirmation'],clarification=dict(
            slot='rejected_expiry_meaning',question='Planner ka expiry plan invalid tha; abhi koi calculation nahin hui. Kaunsa maqsad confirm karte hain?',options=options,numeric=False))
    return generic(raw)


def generic(raw):
    missing=sorted({'metric','operation','time','group','filters','scope','needs'}-set(raw)) if isinstance(raw,dict) else []
    hint=('Plan mein '+', '.join(missing)+' missing hain. ') if missing else 'Planner ki calculation ya conditions valid contract se match nahin kartin. '
    return dict(status='clarify',reasons=['rejected_plan_requires_rephrasing'],clarification=dict(
        slot='rejected_plan_rephrase',question=hint+'Sawal dobara likhein: kis cheez ka total/list, kaunsi tareekh, aur kaunsa product? Koi hisaab execute nahin hua.',options=[],numeric=False))


def confirmed_prediction(raw,text,choice,validate):
    if not validate(choice):raise ValueError('Recovery choice no longer satisfies the frozen plan contract')
    return dict(raw_plan=copy.deepcopy(raw),raw_plan_valid=False,invalid_raw_plan=copy.deepcopy(raw),
        raw_response_text=text,repaired_plan=copy.deepcopy(choice),confirmed_recovery_plan=copy.deepcopy(choice),
        repair_rules=[],plan_origin='user_confirmed_recovery',actual_model_inference=False,
        recovery_confirmed=True)
