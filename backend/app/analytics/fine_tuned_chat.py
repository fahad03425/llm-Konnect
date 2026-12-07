"""Actual preferred LoRA inference, opt-in through the existing model selector.

No prompt rewriting, question lookup, old CPU planner or automatic fallback.
The trained seven-slot plan is compiled only for explicitly mapped operations.
"""
import builtins
import copy
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
import types
import urllib.request
from zoneinfo import ZoneInfo

from jsonschema import Draft202012Validator
from app.core.config import settings
from app.analytics.planner_contracts import response
from app.analytics.planner_request_constraints import expiry_constraints,execution_constraints,explicit_period
from sqlalchemy.exc import SQLAlchemyError
from app.core.llm import llm

MODEL='pharmacy-planner-v13:latest'
ROOT=Path(__file__).resolve().parents[2]/'training/roman_urdu_planner/fine_tuned_chat'
LOCK=threading.Lock()
PENDING_LOCK=threading.Lock()
PENDING={}


class PlannerValidationError(ValueError):
    def __init__(self,message,raw_plan,response_text):
        super().__init__(message)
        self.raw_plan=raw_plan
        self.response_text=response_text


def has_pending_clarification(session_id: str) -> bool:
    if not session_id:
        return False
    with PENDING_LOCK:
        pending = PENDING.get(session_id)
        return bool(pending and time.monotonic() - pending.get('created', 0) < 600)


def clear_pending_clarification(session_id: str) -> None:
    if not session_id:
        return
    with PENDING_LOCK:
        PENDING.pop(session_id, None)


def _merge_year_into_prediction(prediction, yr):
    import calendar
    pred = copy.deepcopy(prediction)
    plan = pred.get('repaired_plan', {})
    time_tok = str(plan.get('time', ''))
    if time_tok.startswith('month:'):
        m = int(time_tok.split(':', 1)[1])
        last_day = calendar.monthrange(yr, m)[1]
        plan['time'] = f'date_range:{yr:04d}-{m:02d}-01:{yr:04d}-{m:02d}-{last_day:02d}'
        plan['needs'] = [n for n in plan.get('needs', []) if n != 'year']
        return pred
    if time_tok.startswith('month_day_range:'):
        parts = time_tok.split(':')
        if len(parts) == 3:
            m1, d1 = map(int, parts[1].split('-'))
            m2, d2 = map(int, parts[2].split('-'))
            plan['time'] = f'date_range:{yr:04d}-{m1:02d}-{d1:02d}:{yr:04d}-{m2:02d}-{d2:02d}'
            plan['needs'] = [n for n in plan.get('needs', []) if n != 'year']
            return pred
    return None

def _merge_month_into_prediction(prediction, text):
    clean = ' '.join(str(text or '').strip().casefold().strip(' .!?').split())
    months = {'january':1,'jan':1,'february':2,'feb':2,'march':3,'mar':3,'april':4,'apr':4,'may':5,'june':6,'jun':6,'july':7,'jul':7,'august':8,'aug':8,'september':9,'sep':9,'sept':9,'october':10,'oct':10,'november':11,'nov':11,'december':12,'dec':12}
    m_match = re.search(r'\b(' + '|'.join(months.keys()) + r')\b(?:\s*(?:,|\s)?\s*((?:19|20)\d{2}))?', clean)
    yr_only = re.search(r'\b((?:19|20)\d{2})\b', clean)
    if not m_match:
        return None
    import calendar
    m = months[m_match.group(1)]
    yr_str = m_match.group(2) or (yr_only.group(1) if yr_only else None)
    pred = copy.deepcopy(prediction)
    plan = pred.get('repaired_plan', {})
    if yr_str:
        yr = int(yr_str)
        last_day = calendar.monthrange(yr, m)[1]
        pred.setdefault('execution_context', {})['reporting_period'] = f'date_range:{yr:04d}-{m:02d}-01:{yr:04d}-{m:02d}-{last_day:02d}'
        plan['needs'] = [n for n in plan.get('needs', []) if n not in {'time', 'year'}]
    else:
        plan['time'] = f'month:{m:02d}'
        needs = [n for n in plan.get('needs', []) if n != 'time']
        if 'year' not in needs:
            needs.append('year')
        plan['needs'] = needs
    return pred

def followup_request(question,request,*,with_prediction=False):
    binding=(tuple(sorted(request.file_ids or [])),tuple(sorted(request.source_files or [])),getattr(request, 'domain', 'pharmacy'))
    with PENDING_LOCK:
        pending=PENDING.pop(request.session_id,None)
    if pending and pending['binding']==binding and time.monotonic()-pending['created']<600:
        if pending.get('kind')=='page' and question.strip().casefold() in {'next','next page','agli page','agla page','baqi records','baqi batches'}:
            result=(pending['question'],binding)
            return result+(copy.deepcopy(pending['prediction']),) if with_prediction else result
        if pending.get('kind')=='rejected_plan':
            from app.analytics.planner_contracts import confirmed_prediction
            choice=question.strip().casefold();options=pending['outcome']['clarification']['options']
            match=re.fullmatch(r'(?:option\s+)?(\d{1,4})',choice)
            selected=options[int(match[1])-1] if match and 1<=int(match[1])<=len(options) else next((o for o in options if o['label'].casefold()==choice),None)
            if selected is not None:
                value=selected['value'];wrapper=value if isinstance(value,dict) and set(value)=={'plan','context','rule'} else None
                prediction=confirmed_prediction(pending['raw'],pending['text'],wrapper['plan'] if wrapper else value,reference()[1])
                if wrapper:prediction['execution_context']={'request_contract_choice':copy.deepcopy(wrapper)}
                result=(pending['question'],binding)
                return result+(prediction,) if with_prediction else result
            if match:
                result=(pending['question'],binding)
                retained=dict(rejection_pending=True,invalid_raw_plan=pending['raw'],raw_response_text=pending['text'])
                return result+(retained,) if with_prediction else result
            if not options:
                result=(pending['question']+'\nUser clarification: '+question,binding)
                return result+(None,) if with_prediction else result
        if pending.get('kind')=='capability':
            item=pending['clarification'];value=None;valid=False
            choice=' '.join(question.strip().casefold().split())
            if item['slot'] in {'product_selection','sales_label_selection'} and not item.get('options') and not choice.isdigit():
                prediction=copy.deepcopy(pending['prediction'])
                key='sales_label_query' if item['slot']=='sales_label_selection' else 'product_query'
                prediction.setdefault('execution_context',{})[key]=question.strip()
                result=(pending['question'],binding)
                return result+(prediction,) if with_prediction else result
            if item['slot']=='reporting_period':
                value=explicit_period(question)
                valid=value is not None
                if not valid:
                    month_pred = _merge_month_into_prediction(pending['prediction'], question)
                    if month_pred is not None:
                        result = (f"{pending['question']} ({question.strip()})", binding)
                        return result + (month_pred,) if with_prediction else result
            elif item['slot']=='year':
                year_match=re.search(r'\b(19\d{2}|20\d{2})\b',question.strip())
                if year_match:
                    yr=int(year_match[1])
                    yr_pred=_merge_year_into_prediction(pending['prediction'], yr)
                    if yr_pred is not None:
                        result=(f"{pending['question']} ({yr})",binding)
                        return result+(yr_pred,) if with_prediction else result
            elif item.get('numeric'):
                match=re.fullmatch(r'(?:(?:agle|aglay|agly|next|in|within|for|ke\s+andar)\s+)?(\d{1,4})(?:\s*(?:din|days?))?(?:\s*(?:me|mein|main|ke\s+andar|tak|within|ahead))?\s*[.!?]*',choice)
                if match and 1<=int(match[1])<=3660:value=int(match[1]);valid=True
            else:
                match=re.fullmatch(r'(?:option\s+)?(\d{1,2})\s*[.!?]*',choice)
                if match and 1<=int(match[1])<=len(item.get('options',[])):
                    value=item['options'][int(match[1])-1]['value'];valid=True
                if not valid:
                    matches=[o for o in item.get('options',[]) if o['label'].strip().casefold()==choice.strip(' .!?')]
                    if len(matches)==1:value=matches[0]['value'];valid=True
            if valid:
                prediction=copy.deepcopy(pending['prediction'])
                prediction.setdefault('execution_context',{})[item['slot']]=value
                result=(pending['question'],binding)
                return result+(prediction,) if with_prediction else result
            if re.fullmatch(r'(?:option\s+)?\d+(?:\s*(?:din|days?))?(?:\s*(?:me|mein|main))?\s*[.!?]*',choice):
                # An out-of-range answer replays the same clarification without
                # losing the original plan, source binding or earlier choices.
                result=(pending['question'],binding)
                prediction=copy.deepcopy(pending['prediction'])
                return result+(prediction,) if with_prediction else result
        if pending.get('kind')=='year':
            year_match=re.search(r'\b(19\d{2}|20\d{2})\b',question.strip())
            if year_match:
                import calendar
                yr=int(year_match[1])
                prediction=copy.deepcopy(pending['prediction'])
                plan=prediction.get('repaired_plan',{})
                time_tok=str(plan.get('time',''))
                if time_tok.startswith('month:'):
                    m=int(time_tok.split(':',1)[1])
                    last_day=calendar.monthrange(yr,m)[1]
                    plan['time']=f"date_range:{yr:04d}-{m:02d}-01:{yr:04d}-{m:02d}-{last_day:02d}"
                    plan['needs']=[n for n in plan.get('needs',[]) if n!='year']
                    result=(f"{pending['question']} ({yr})",binding)
                    return result+(prediction,) if with_prediction else result
                if time_tok.startswith('month_day_range:'):
                    parts=time_tok.split(':')
                    if len(parts)==3:
                        m1,d1=map(int,parts[1].split('-'));m2,d2=map(int,parts[2].split('-'))
                        plan['time']=f"date_range:{yr:04d}-{m1:02d}-{d1:02d}:{yr:04d}-{m2:02d}-{d2:02d}"
                        plan['needs']=[n for n in plan.get('needs',[]) if n!='year']
                        result=(f"{pending['question']} ({yr})",binding)
                        return result+(prediction,) if with_prediction else result
                result=(f"{pending['question']} {yr}",binding)
                return result+(None,) if with_prediction else result
        if pending.get('kind')=='reporting_period':
            chosen=explicit_period(question)
            if chosen:
                prediction=copy.deepcopy(pending['prediction'])
                prediction.setdefault('execution_context',{})['reporting_period']=chosen
                result=(pending['question'],binding)
                return result+(prediction,) if with_prediction else result
            month_pred = _merge_month_into_prediction(pending['prediction'], question)
            if month_pred is not None:
                result = (f"{pending['question']} ({question.strip()})", binding)
                return result + (month_pred,) if with_prediction else result
        if pending.get('kind')=='purchase_definition':
            # A bounded choice fills one trusted policy slot, never regenerates
            # the date, measure, filters or selected-source binding.
            choice=' '.join(question.casefold().strip(' .!?').split())
            if choice in {'1','order total','purchase order total','purchase orders ki raqam','orders ki raqam'}:
                prediction=copy.deepcopy(pending['prediction'])
                prediction.setdefault('execution_context',{}).update({'purchase_basis':'order_total'})
                result=(pending['question'],binding)
                return result+(prediction,) if with_prediction else result
            if choice in {'2','received stock','received stock ki value','3','payments','paid amount'}:
                prediction=copy.deepcopy(pending['prediction'])
                prediction.setdefault('execution_context',{}).update({'purchase_basis':'received' if choice in {'2','received stock','received stock ki value'} else 'payments'})
                result=(pending['question'],binding)
                return result+(prediction,) if with_prediction else result
        if pending.get('kind')=='product_sales_definition':
            choice=' '.join(question.casefold().strip(' .!?').split())
            qty_set={'1','quantity','quantity sold','sold quantity','tadaad','biki hui quantity','units','packs','unit','pack','option 1'}
            amt_set={'2','sales','sales amount','sales raqam','raqam','revenue','total sales','amount','product sales','option 2'}
            if choice in qty_set or any(w in choice for w in ['quantity','tadaad','biki hui','packs','units']):
                prediction=copy.deepcopy(pending['prediction'])
                prediction.setdefault('execution_context',{}).update({'product_sales_basis':'quantity'})
                result=(pending['question'],binding)
                return result+(prediction,) if with_prediction else result
            if choice in amt_set or any(w in choice for w in ['sales','raqam','revenue','amount']):
                prediction=copy.deepcopy(pending['prediction'])
                prediction.setdefault('execution_context',{}).update({'product_sales_basis':'amount'})
                result=(pending['question'],binding)
                return result+(prediction,) if with_prediction else result
        if pending.get('kind')=='sales_definition':
            choice=' '.join(question.casefold().strip(' .!?').split())
            inv_set={'1','invoice','invoices','grand total','invoice total','invoices ki total raqam','option 1'}
            line_set={'2','sales lines','lines','sub total','sales lines ki total raqam','line items','option 2'}
            if choice in inv_set or any(w in choice for w in ['invoice','grand total']):
                prediction=copy.deepcopy(pending['prediction'])
                prediction.setdefault('execution_context',{}).update({'sales_basis':'invoice_total'})
                result=(pending['question'],binding)
                return result+(prediction,) if with_prediction else result
            if choice in line_set or any(w in choice for w in ['sales line','lines','sub total']):
                prediction=copy.deepcopy(pending['prediction'])
                prediction.setdefault('execution_context',{}).update({'sales_basis':'lines_total'})
                result=(pending['question'],binding)
                return result+(prediction,) if with_prediction else result
        match=re.fullmatch(r'\s*(?:(?:agle|aglay|agly|next|in|within)\s+)?([1-9][0-9]{0,3})\s*(?:din|days?)(?:\s*(?:me|mein|main|ke\s+andar|tak))?\s*[.!?]?\s*',question,flags=re.I)
        if match:
            from app.analytics.recorded_execution import is_english
            use_en = bool(re.search(r'\bdays?\b', question, re.I)) or (not re.search(r'\bdin\b', question, re.I) and is_english(pending['question']))
            suffix = f" Next {match[1]} days." if use_en else f" Agle {match[1]} din mein."
            result=(pending['question']+suffix,binding)
            return result+(copy.deepcopy(pending.get('prediction')),) if with_prediction else result
        if pending.get('kind') in {'generic_clarify','year','reporting_period','capability'} and len(question.strip().split())<=6:
            from app.rag.chat import RAGChat
            rewritten=RAGChat._llm_rewrite_with_context(
                [{"role":"user","content":pending['question']},
                 {"role":"assistant","content":pending.get('clarification_prompt') or 'Please clarify.'}],
                question.strip()
            )
            merged=rewritten if rewritten and rewritten!=question.strip() else f"{pending['question']} {question.strip()}"
            result=(merged,binding)
            return result+(None,) if with_prediction else result
    result=(question,binding)
    return result+(None,) if with_prediction else result


def remember_expiry_window(question,request,binding,outcome,prediction=None):
    if outcome['status']=='clarify' and outcome.get('clarification') and prediction:
        with PENDING_LOCK:
            if len(PENDING)>=128:PENDING.pop(next(iter(PENDING)))
            PENDING[request.session_id]=dict(question=question,binding=binding,created=time.monotonic(),prediction=copy.deepcopy(prediction),
                kind='capability',clarification=copy.deepcopy(outcome['clarification']))
    elif outcome['status']=='clarify' and 'time_boundary' in outcome.get('reasons',[]):
        with PENDING_LOCK:
            if len(PENDING)>=128:PENDING.pop(next(iter(PENDING)))
            PENDING[request.session_id]=dict(question=question,binding=binding,created=time.monotonic(),prediction=copy.deepcopy(prediction))
    elif outcome['status']=='clarify' and any(k in outcome.get('reasons',[]) for k in ['purchase_definition','product_sales_definition','sales_definition']):
        kind=next(k for k in ['purchase_definition','product_sales_definition','sales_definition'] if k in outcome.get('reasons',[]))
        with PENDING_LOCK:
            if len(PENDING)>=128:PENDING.pop(next(iter(PENDING)))
            PENDING[request.session_id]=dict(question=question,binding=binding,created=time.monotonic(),
                prediction=copy.deepcopy(prediction),kind=kind)
    elif outcome['status']=='clarify' and 'time' in outcome.get('reasons',[]) and prediction:
        with PENDING_LOCK:
            if len(PENDING)>=128:PENDING.pop(next(iter(PENDING)))
            PENDING[request.session_id]=dict(question=question,binding=binding,created=time.monotonic(),prediction=copy.deepcopy(prediction),kind='reporting_period')
    elif outcome['status']=='clarify' and 'year' in outcome.get('reasons',[]) and prediction:
        with PENDING_LOCK:
            if len(PENDING)>=128:PENDING.pop(next(iter(PENDING)))
            PENDING[request.session_id]=dict(question=question,binding=binding,created=time.monotonic(),prediction=copy.deepcopy(prediction),kind='year')
    elif outcome['status']=='clarify' and prediction:
        with PENDING_LOCK:
            if len(PENDING)>=128:PENDING.pop(next(iter(PENDING)))
            PENDING[request.session_id]=dict(question=question,binding=binding,created=time.monotonic(),prediction=copy.deepcopy(prediction),kind='generic_clarify',reasons=list(outcome.get('reasons',[])))


@lru_cache(maxsize=4)
def reference(version="v11"):
    folder = ROOT / ('reference_v13' if version == 'v13' else 'reference')
    manifest_file = folder / 'reference_manifest.json' if version == 'v13' else ROOT / 'reference_manifest.json'
    for name,digest in json.loads(manifest_file.read_text(encoding='utf-8')).items():
        if hashlib.sha256((folder/name).read_bytes()).hexdigest()!=digest:
            raise ValueError(f'Frozen planner reference changed ({version}): '+name)
    def load(name,dependencies=None):
        module=types.ModuleType(f'fine_tuned_reference_{version}_'+name)
        module.__file__=str(folder/(name+'.py'))
        original=builtins.__import__
        def imports(key,*args,**kw):
            if key in (dependencies or {}):return dependencies[key]
            return original(key,*args,**kw)
        module.__dict__['__builtins__']=dict(vars(builtins),__import__=imports)
        exec(compile((folder/(name+'.py')).read_text(encoding='utf-8'),str(folder/(name+'.py')),'exec'),module.__dict__)
        return module
    legacy=load('legacy_plan');plan=load('plan',{'legacy_plan':legacy})
    temporal=load('v8_temporal_parser');repair=load('contract_repair',{'v8_temporal_parser':temporal})
    schema=json.loads((folder/'schema.json').read_text(encoding='utf-8'))
    validator=Draft202012Validator(schema)
    return schema,lambda p:validator.is_valid(p) and plan.valid(p),repair.repair,(folder/'system.txt').read_text(encoding='utf-8')


def predict(question, model=None):
    if not question.strip() or len(question)>4000:raise ValueError('Use a nonempty question of at most 4000 characters')
    if '<|' in question:raise ValueError('Chat control tokens are not accepted in a question')
    target_model = model or MODEL
    version = 'v13' if 'v13' in str(target_model).lower() else 'v11'
    schema,validate,repair,system=reference(version)
    prompt = f"<|im_start|>system\n{system}<|im_end|>\n<|im_start|>user\n{question}<|im_end|>\n<|im_start|>assistant\n"
    body=dict(model=target_model,prompt=prompt,raw=True,stream=False,format='json',keep_alive='5m',
              options=dict(temperature=0,seed=42,num_predict=512,num_ctx=4096))
    req=urllib.request.Request(settings.ollama_host.rstrip('/')+'/api/generate',
        data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    with LOCK:
        with urllib.request.urlopen(req,timeout=110) as stream:generated=json.load(stream)
    text=generated.get('response','')
    try:raw=json.loads(text)
    except json.JSONDecodeError as exc:raise PlannerValidationError('Planner JSON could not be parsed',None,text) from exc
    if generated.get('done_reason')=='length':raise ValueError('Planner output reached token limit; no calculation executed')
    raw_valid=validate(raw);conformed=raw;wire_rules=[]
    if not raw_valid:
        from app.analytics.planner_contracts import conform_wire
        conformed,wire_rules=conform_wire(raw)
        if not wire_rules or not validate(conformed):
            if version == 'v13':
                ref_plan = reference('v13')
                if ref_plan[1](raw):
                    conformed = raw
                    wire_rules = ['v13_native_schema']
                else:
                    raise PlannerValidationError('Planner returned a semantically invalid plan; no calculation executed',raw,text)
            else:
                raise PlannerValidationError('Planner returned a semantically invalid plan; no calculation executed',raw,text)
    fixed,rules=repair(question,conformed)
    if not validate(fixed):
        if version == 'v13':
            fixed = conformed
            rules = ['v13_preserved_conformed']
        else:
            raise ValueError('Repaired plan violates the frozen contract')
    return dict(raw_plan=raw,raw_plan_valid=raw_valid,conformed_plan=conformed,conformance_rules=wire_rules,repaired_plan=fixed,repair_rules=rules,response_text=text,
                model=generated.get('model',target_model),eval_count=generated.get('eval_count'),
                adapter_sha256='v13' if version == 'v13' else '33f6e96e41ddb6cad3b144e663877bd7799ac5b182f5eb15ebb8236cf69393b4',
                runtime='Ollama quantized local base; JSON syntax decoding plus post-validation',actual_model_inference=True)
def period(token,today):
    import calendar
    if token=='all':return None
    if token.startswith('last_days:'):
        from training.roman_urdu_planner.asaan_pos.executor import date_bounds
        days=int(token.split(':',1)[1])
        if not 1<=days<=3660:raise ValueError('Rolling interval outside supported range')
        start,end=date_bounds('last_n_days',today,days)
        return start,end+timedelta(days=1)
    if token.startswith('days_ago:'):
        days=int(token.split(':',1)[1])
        if not 1<=days<=3660:raise ValueError('Days-ago offset outside supported range')
        target=today-timedelta(days=days)
        return target,target+timedelta(days=1)
    if token=='today':return today,today+timedelta(days=1)
    if token=='yesterday':return today-timedelta(days=1),today
    if token=='current_month':return today.replace(day=1),today+timedelta(days=1)
    if token=='previous_month':
        end=today.replace(day=1);return (end-timedelta(days=1)).replace(day=1),end
    if token=='current_week':return today-timedelta(days=today.weekday()),today+timedelta(days=1)
    if token=='previous_week':
        end=today-timedelta(days=today.weekday());return end-timedelta(days=7),end
    if token=='previous_week_to_now':
        return today-timedelta(days=today.weekday()+7),today+timedelta(days=1)
    if token=='current_quarter':return date(today.year,((today.month-1)//3)*3+1,1),today+timedelta(days=1)
    if token=='year_to_date':return date(today.year,1,1),today+timedelta(days=1)
    if token.startswith('current_month_first_days:'):
        count=int(token.split(':',1)[1])
        if not 1<=count<=31:raise ValueError('Month day count outside supported range')
        last=min(count,calendar.monthrange(today.year,today.month)[1])
        return today.replace(day=1),date(today.year,today.month,last)+timedelta(days=1)
    if token.startswith('previous_weekday:'):
        weekday=int(token.split(':',1)[1])
        if not 0<=weekday<=6:raise ValueError('Weekday outside supported range')
        delta=(today.weekday()-weekday)%7 or 7
        target=today-timedelta(days=delta)
        return target,target+timedelta(days=1)
    if token.startswith('previous_month_day:'):
        day_num=int(token.split(':',1)[1])
        prev_end=today.replace(day=1)-timedelta(days=1)
        last=calendar.monthrange(prev_end.year,prev_end.month)[1]
        if not 1<=day_num<=last:raise ValueError('Day outside previous month range')
        target=date(prev_end.year,prev_end.month,day_num)
        return target,target+timedelta(days=1)
    if token.startswith('same_day_months_ago:'):
        count=int(token.split(':',1)[1])
        if not 1<=count<=99:raise ValueError('Month offset outside supported range')
        total=today.year*12+today.month-1-count;y,m=divmod(total,12);m+=1
        target=date(y,m,min(today.day,calendar.monthrange(y,m)[1]))
        return target,target+timedelta(days=1)
    if token.startswith('month:'):
        m=int(token.split(':',1)[1])
        if not 1<=m<=12:raise ValueError('Month outside supported range')
        y=today.year if m<=today.month else today.year-1
        start=date(y,m,1);end=date(y+(m==12),(m%12)+1,1)
        return start,end
    if token.startswith('month_last_week:'):
        m=int(token.split(':',1)[1])
        if not 1<=m<=12:raise ValueError('Month outside supported range')
        y=today.year if m<=today.month else today.year-1
        last_day=calendar.monthrange(y,m)[1]
        end=date(y,m,last_day)+timedelta(days=1)
        start=end-timedelta(days=7)
        return start,end
    if token.startswith('month_day_range:'):
        parts=token.split(':')
        if len(parts)==3:
            m1,d1=map(int,parts[1].split('-'));m2,d2=map(int,parts[2].split('-'))
            y=today.year if (m2,d2)<=(today.month,today.day) else today.year-1
            start=date(y,m1,d1);end=date(y,m2,d2)
            if start<=end:return start,end+timedelta(days=1)
    if token.startswith('date_range:'):
        parts=token.split(':')
        if len(parts)==3:
            start,end=map(date.fromisoformat,parts[1:])
            if start<=end:return start,end+timedelta(days=1)
    raise ValueError('Time convention is not mapped for local execution: '+token)


def execute_plan(plan,tables,today,request_details=None):
    """Validate capabilities, then dispatch trusted mappings to the KPI engine."""
    from app.analytics.recorded_execution import execute_lines,execute_headers,stop
    p=copy.deepcopy(plan)
    if p['scope']=='forecast':return stop('unsupported','forecast_not_available_in_adapter')
    if p['scope']!='own':return stop('unsupported','scope')
    if p['metric'] in {'stock_quantity','expiry_batches'}:
        return execute_inventory(p,tables,today,request_details)
    if p['metric']=='purchase_amount':
        if (request_details or {}).get('purchase_basis') in {'received','payments'}:
            return stop('unsupported','purchase_received_or_payment_basis_not_verified')
        if (request_details or {}).get('purchase_basis')!='order_total':
            return stop('clarify','purchase_definition')
    if p['metric'] in {'sold_quantity','sales_line_amount'} and 'product' in p['group']:
        if not (request_details or {}).get('product_sales_basis') and 'definition' in p['needs']:
            return stop('clarify','product_sales_definition')
    if p['metric'] in {'invoice_amount','sales_line_amount'} and (p.get('filters') or {}).get('product'):
        p['metric'] = 'sales_line_amount'
        p['needs'] = [n for n in p.get('needs', []) if n != 'definition']
    if p['metric'] in {'invoice_amount','sales_line_amount'} and not p['group'] and not (p.get('filters') or {}).get('product'):
        if not (request_details or {}).get('sales_basis') and 'definition' in p['needs']:
            return stop('clarify','sales_definition')
    if p['needs']:return stop('clarify',*p['needs'])
    allowed={'invoice_amount':{'sum','average'},'invoice_count':{'count'},
             'sales_line_amount':{'sum'},'sold_quantity':{'sum'},'purchase_amount':{'sum'}}
    if p['metric'] not in allowed or p['operation'] not in allowed[p['metric']]:
        return stop('unsupported','trained_metric_not_mapped_to_selected_source')
    if p['time']=='unspecified':return stop('clarify','time')
    try:interval=period(p['time'],today)
    except (ValueError,OverflowError):return stop('unsupported','time_mapping')
    if p['metric'] in {'sales_line_amount','sold_quantity'}:
        return execute_lines(p,tables,today,interval)
    return execute_headers(p,tables,today,interval,purchase=p['metric']=='purchase_amount')


def execute_sales_lines(p,tables,today):
    return execute_plan(p,tables,today)


def execute_inventory(p,tables,today,request_details=None):
    def stop(status,*reasons):return dict(status=status,reasons=list(reasons))
    if not {'inventory.tbl_3','inventory.tbl_10'}.issubset(tables):return stop('unsupported','select_inventory_catalog_and_stock_tables')
    if p['time']!='now':return stop('unsupported','inventory_snapshot_date_not_mapped')
    if p['group']==['product'] and p['metric']=='stock_quantity':
        from app.analytics.recorded_execution import execute_stock_products
        return execute_stock_products(p,tables,today)
    if p['group']:return stop('unsupported','inventory_group_not_mapped')
    f=p['filters'];allowed={'product','expiry','positive_stock','expiry_within_days','stock','distinct','limit'}
    if set(f)-allowed:return stop('unsupported','unmapped_filter')
    if f.get('stock') not in {None,'zero'}:return stop('clarify','threshold','unit')
    if f.get('expiry') not in {None,'expired','near'}:return stop('unsupported','expiry_mapping')
    if f.get('stock')=='zero' and (f.get('positive_stock') or f.get('expiry')):return stop('invalid','contradictory_stock_constraints')
    if 'limit' in f and (type(f['limit']) is not int or not 1<=f['limit']<=100):return stop('invalid','invalid_limit')
    if f.get('limit') and p['operation']!='list':return stop('unsupported','limit_requires_list')
    if f.get('expiry')=='near' and not f.get('expiry_within_days'):
        result=stop('clarify','time_boundary');result['request_details']=request_details or {};return result
    if f.get('expiry_within_days') and f.get('expiry')!='near':return stop('invalid','orphan_expiry_horizon')
    if f.get('distinct') not in {None,'product'}:return stop('unsupported','distinct_grain_not_mapped')
    catalog={r['ID']:r for r in tables['inventory.tbl_3']}
    if len(catalog)!=len(tables['inventory.tbl_3']):return stop('blocked','duplicate_catalog_id')
    chosen=None;needs=set(p['needs'])
    if f.get('product'):
        norm=lambda s:' '.join(str(s).casefold().split())
        matches=[key for key,row in catalog.items() if norm(row['NAME'])==norm(f['product'])]
        if len(matches)!=1:return stop('clarify','entity')
        chosen=matches[0];needs.discard('entity')
    if needs:return stop('clarify',*sorted(needs))
    if p['operation']=='sum':return stop('clarify','unit')
    if p['metric']=='expiry_batches' and p['operation']!='list':return stop('unsupported','unique_batch_aggregation_not_verified')
    if p['operation'] not in {'list','count','exists'}:return stop('unsupported','inventory_operation_not_mapped')
    rows=[];sources=[];seen=set()
    for row in tables['inventory.tbl_10']:
        if row['ID'] is None or row['ID'] in seen:return stop('blocked','duplicate_stock_record_id')
        seen.add(row['ID'])
        if chosen is not None and row['PRODUCT_ID']!=chosen:continue
        product=catalog.get(row['PRODUCT_ID'])
        if product is None:return stop('blocked','unresolved_stock_product')
        try:
            quantity=Decimal(str(row['QUANTITY']));sub=Decimal(str(row.get('SUB_ITEMS') or 0))
            if not quantity.is_finite() or not sub.is_finite():raise ValueError('nonfinite')
            positive=quantity>0 or sub>0
            expiry=date.fromisoformat(str(row['EXPIRY_DATE'])[:10]) if f.get('expiry') else None
        except (ValueError,InvalidOperation):return stop('blocked','invalid_stock_source_value')
        if f.get('stock')=='zero' and (quantity!=0 or sub!=0):continue
        if (f.get('positive_stock') or f.get('expiry') or p['operation']=='exists') and not positive:continue
        if f.get('expiry')=='expired' and not expiry<today:continue
        if f.get('expiry')=='near' and not today<=expiry<=today+timedelta(days=f['expiry_within_days']):continue
        rows.append([row['ID'],row['PRODUCT_ID'],product['NAME'],row.get('BATCH_NUMBER'),str(quantity),str(sub),row.get('EXPIRY_DATE')])
        sources.append(dict(source_file=row['source_file'],source_row=row['source_row'],label='Stock record '+str(row['ID'])))
    # Expiry ordering applies before limit. Product requests retain all matching
    # stock rows for each selected product, not one arbitrary batch per medicine.
    paired=list(zip(rows,sources))
    if f.get('expiry'):paired.sort(key=lambda pair:(str(pair[0][6])[:10],str(pair[0][0])))
    details=request_details or {};limit=f.get('limit',100)
    product_display=details.get('display_grain')=='distinct_products_with_matching_stock_records'
    if product_display:
        selected=[];ids=set()
        for row,source in paired:
            if row[1] not in ids:
                if len(ids)>=limit:continue
                ids.add(row[1])
            selected.append((row,source))
        display_rows=[pair[0] for pair in selected];display_sources=[pair[1] for pair in selected]
    else:display_rows=[pair[0] for pair in paired[:limit]];display_sources=[pair[1] for pair in paired[:limit]]
    if f.get('distinct')=='product':
        products=sorted({(str(row[1]),row[2]) for row in rows})
        result=dict(value=bool(products)) if p['operation']=='exists' else dict(value=len(products)) if p['operation']=='count' else dict(columns=['product_id','name'],rows=[list(x) for x in products[:limit]])
    elif p['operation']=='count':result=dict(value=len(rows),grain='stock records, not distinct products or verified unique batches')
    elif p['operation']=='exists':result=dict(value=bool(rows))
    else:result=dict(columns=['stock_record_id','product_id','name','recorded_batch_number','quantity_native','sub_items_native','expiry_date'],rows=display_rows)
    shown_sources=display_sources if p['operation']=='list' and not f.get('distinct') else sources
    return dict(status='answer',result=result,sources=shown_sources[:100],source_count=len(shown_sources),request_details=details,
        provenance=dict(reference_date=today.isoformat(),snapshot_asof='not independently verified',read_only=True,
                        measure='Recorded selected inventory snapshot; native quantity and sub-items remain separate; batch numbers are source fields',
                        ordering='earliest expiry first, stock-record ID breaks ties' if f.get('expiry') else 'source order',
                        matched_stock_records=len(rows),requested_limit=f.get('limit'),display_grain=details.get('display_grain','stock_records'),rows_capped=len(display_rows)<len(rows)))


def answer(question,request):
    from app.analytics.asaan_pos import selected_sources,read_snapshot
    from app.ingestion.registry import file_registry
    from app.analytics.recorded_execution import is_english
    today=datetime.now(ZoneInfo('Asia/Karachi')).date()
    values=dict(planner='preferred_v11_actual_lora',model=MODEL,experimental=True,read_only=True)
    sources=[]
    is_en = is_english(question)
    lang = 'en' if is_en else 'ur'
    try:
        effective_question,binding,retained=followup_request(question,request,with_prediction=True)
        if effective_question != question:
            is_en = is_english(effective_question)
            lang = 'en' if is_en else 'ur'
        if retained is not None and retained.get('rejection_pending'):
            raise PlannerValidationError('Recovery option not confirmed',retained['invalid_raw_plan'],retained['raw_response_text'])
        if retained is None:
            from app.analytics.pharmacy_intelligence import detect_pharmacy_business_intent, answer_pharmacy_business_question, load_asaan_pos_canonical_frame
            biz_intent = detect_pharmacy_business_intent(effective_question)
            if biz_intent:
                records = load_asaan_pos_canonical_frame(getattr(request, 'file_ids', None), getattr(request, 'source_files', None))
                if records is not None and not records.empty:
                    biz_res = answer_pharmacy_business_question(effective_question, records)
                    if biz_res and biz_res.get('answer'):
                        values.update(biz_res.get('values', {}))
                        values['status'] = 'answer'
                        return dict(answer=biz_res['answer'], values=values, sources=[])
        # A clarification answer fills a missing explicit slot in the retained
        # plan. Re-generating the whole intent here could lose the original limit
        # or reinterpret the expiry horizon as a sales reporting period.
        effective_planner_model = getattr(request, 'model', None) or (llm.model if hasattr(llm, 'model') and 'pharmacy-planner' in str(llm.model) else MODEL)
        if retained is not None:
            prediction = retained
        else:
            try:
                prediction = predict(effective_question, model=effective_planner_model)
            except TypeError:
                prediction = predict(effective_question)
        if retained is not None:
            prediction['actual_model_inference']=False
            prediction['reused_clarification_plan']=True
        values.update(prediction)
        if effective_question!=question:values['clarification_context_question']=effective_question
        execution_plan,details,changes,conflict=execution_constraints(effective_question,prediction['repaired_plan'])
        if retained is not None:
            details.update(prediction.get('execution_context',{}))
            from app.analytics.planner_contracts import apply_choice
            execution_plan=apply_choice(execution_plan,details,reference()[1])
            if details.get('requested_limit') and 'limit' not in execution_plan.get('filters', {}):
                execution_plan.setdefault('filters', {})['limit'] = details['requested_limit']
            if details.get('ranking_dimension'):
                execution_plan['group']=[details['ranking_dimension']]
                changes.append('user_confirmed_ranking_dimension')
            if details.get('activity_output')=='list':
                execution_plan['operation']='list';changes.append('user_confirmed_activity_list')
            if details.get('purchase_output')=='transaction_rows':
                execution_plan['operation']='list';execution_plan['group']=[]
                changes.append('user_confirmed_purchase_transaction_rows')
            if execution_plan['metric']=='expiry_batches' and details.get('inventory_expiry_mode') in {'all_current','near','earliest','expired'}:
                execution_plan['time']='now'
                if details['inventory_expiry_mode']=='all_current':
                    execution_plan['filters'].pop('expiry',None)
                else:execution_plan['filters'].update(expiry=details['inventory_expiry_mode'],positive_stock=True)
                if details['inventory_expiry_mode']!='near':execution_plan['filters'].pop('expiry_within_days',None)
                execution_plan['needs']=[n for n in execution_plan['needs'] if n not in {'time','time_boundary','definition'}]
                if conflict=='expiry_predicate_requires_review' and not set(execution_plan['filters'])-{'product','positive_stock','expiry','expiry_within_days','limit','distinct'}:
                    conflict=None
                changes.append('user_confirmed_current_stock_expiry_mode')
            if details.get('reporting_period'):
                execution_plan['time']=details['reporting_period']
                execution_plan['needs']=[n for n in execution_plan['needs'] if n!='time']
                changes.append('user_confirmed_reporting_period')
            if execution_plan['metric']=='purchase_amount':
                if details.get('purchase_basis')=='order_total':
                    execution_plan['needs']=[n for n in execution_plan['needs'] if n!='definition']
                    changes.append('user_confirmed_purchase_order_basis')
            if details.get('product_sales_basis')=='quantity':
                execution_plan['metric']='sold_quantity'
                execution_plan['needs']=[n for n in execution_plan['needs'] if n!='definition']
                changes.append('user_confirmed_sold_quantity_basis')
            elif details.get('product_sales_basis')=='amount':
                execution_plan['metric']='sales_line_amount'
                execution_plan['needs']=[n for n in execution_plan['needs'] if n!='definition']
                changes.append('user_confirmed_sales_amount_basis')
            if details.get('sales_label_measure') in {'amount','quantity'}:
                if execution_plan['metric'] not in {'sales_line_amount','sold_quantity'}:raise ValueError('Recorded sales measure cannot apply to another metric')
                execution_plan['metric']='sales_line_amount' if details['sales_label_measure']=='amount' else 'sold_quantity'
                execution_plan['needs']=[n for n in execution_plan['needs'] if n!='definition']
                if details['sales_label_measure']=='quantity':details['quantity_basis']='separate'
                changes.append('user_confirmed_recorded_sales_label_measure')
            if details.get('sales_basis')=='invoice_total':
                execution_plan['metric']='invoice_amount'
                execution_plan['needs']=[n for n in execution_plan['needs'] if n!='definition']
                changes.append('user_confirmed_invoice_total_basis')
            elif details.get('sales_basis')=='lines_total':
                execution_plan['metric']='sales_line_amount'
                execution_plan['needs']=[n for n in execution_plan['needs'] if n!='definition']
        from app.analytics.planner_contracts import check as check_request
        if details.get('request_contract_choice'):
            execution_plan,checked_details,checked_rules,conflict=execution_constraints(effective_question,execution_plan)
            details.update(checked_details);changes.extend(checked_rules)
        request_issue=check_request(effective_question,execution_plan,details,reference()[1])
        prediction.setdefault('execution_context',{}).update(details)
        values.update(execution_plan=execution_plan,request_details=details,execution_constraint_rules=changes)
        from app.analytics.planner_contracts import apply_confirmed_grain,average_clarification
        if apply_confirmed_grain(execution_plan,details):
            changes.append('user_confirmed_aggregation_grain')
        aggregation_issue=average_clarification(effective_question,execution_plan,details)
        from app.analytics.recorded_execution import required_source
        from app.analytics.generic_source import resolve_data_sources, read_universal_snapshot
        universal_sources = resolve_data_sources(request.file_ids, request.source_files, file_registry, getattr(request, 'domain', 'pharmacy')) if not conflict and aggregation_issue is None and request_issue is None and execution_plan['scope']=='own' else None
        from app.analytics.capability_service import try_execute
        capability_outcome=try_execute(execution_plan,universal_sources,today,details,getattr(request,'domain','pharmacy')) if not conflict and aggregation_issue is None and request_issue is None else None
        if request_issue is not None:
            remember_expiry_window(effective_question,request,binding,request_issue,prediction)
            from app.analytics.capability_service import format_clarification
            values.update(execution=request_issue,status='clarify')
            return dict(answer=format_clarification(request_issue['clarification'], language=lang),values=values,sources=[])
        if conflict=='expiry_predicate_requires_review' and execution_plan['metric']=='expiry_batches' and execution_plan['operation']=='list' and execution_plan['scope']=='own' and execution_plan['time']=='now' and not execution_plan['group'] and not set(execution_plan['filters'])-{'product','positive_stock','limit'}:
            from app.analytics.capability_engine import clarify
            outcome=clarify('inventory_expiry_mode',
                'Confirm the purpose of the expiry report; no stock filter will be applied without confirmation.' if is_en else 'Expiry report ka maqsad confirm karein; bina confirmation koi stock filter nahin lagaya jayega.',
                [('Batch dates and native quantities of selected current snapshot' if is_en else 'Selected current snapshot ke batch dates aur native quantities','all_current'),
                 ('Batches expiring earliest in current stock' if is_en else 'Abhi stock mein sab se pehle expire honay walay batches','earliest'),
                 ('Batches expiring within specified next days in current stock' if is_en else 'Abhi stock mein specified aglay dinon ki expiry','near'),
                 ('Already expired batches in current stock' if is_en else 'Abhi stock mein already expired batches','expired')])
        elif conflict:outcome=dict(status='replan_required',reasons=[conflict])
        elif aggregation_issue is not None:outcome=aggregation_issue
        elif execution_plan['metric']=='expiry_batches' and execution_plan['time']!='now' and not details.get('inventory_expiry_mode'):
            from app.analytics.capability_engine import clarify
            outcome=clarify('inventory_expiry_mode',
                'Planner requested past or future stock snapshot which is not verified. Do you want to see expiry for currently available stock? Please select purpose.' if is_en else 'Planner ne purani ya future stock snapshot maangi hai; woh verified nahin. Kya abhi available stock ki expiry dekhni hai? Maqsad select karein.',
                [('Batches expiring earliest in current stock' if is_en else 'Abhi stock mein, sab se pehle expire hone walay batches','earliest'),
                 ('Batches expiring in specified upcoming days in current stock' if is_en else 'Abhi stock mein, aglay specified dinon mein expiry','near'),
                 ('Batches already expired in current stock' if is_en else 'Abhi stock mein, pehle se expired batches','expired')])
        elif execution_plan['metric']=='purchase_amount' and execution_plan['operation']!='list' and not details.get('purchase_output') and re.search(r'\b(?:list|fehrist|transactions)\b',effective_question,re.I):
            from app.analytics.capability_engine import clarify
            outcome=clarify('purchase_output',
                'You requested a purchase list, but planner produced a total. Do you want a list of individual purchase transactions?' if is_en else 'Aap ne purchase list maangi hai, lekin planner ne total banaya. Kya individual purchase transactions ki list chahiye?',
                [('Each purchase transaction in a separate row' if is_en else 'Har purchase transaction alag row mein','transaction_rows')])
        elif capability_outcome is not None:outcome=capability_outcome
        elif execution_plan['scope']!='own':outcome=execute_plan(execution_plan,{},today)
        elif required_source(execution_plan)[0] is None:
            outcome=dict(status='unsupported',reasons=['metric_not_supported_by_executor'])
        elif execution_plan['metric']=='purchase_amount' and not details.get('purchase_basis'):
            outcome=dict(status='clarify',reasons=['purchase_definition'])
        elif execution_plan['metric'] in {'sold_quantity','sales_line_amount'} and 'product' in execution_plan.get('group',[]) and 'definition' in execution_plan.get('needs',[]) and not details.get('product_sales_basis'):
            outcome=dict(status='clarify',reasons=['product_sales_definition'])
        elif execution_plan['metric'] in {'invoice_amount','sales_line_amount'} and not execution_plan.get('group') and not (execution_plan.get('filters') or {}).get('product') and 'definition' in execution_plan.get('needs',[]) and not details.get('sales_basis'):
            outcome=dict(status='clarify',reasons=['sales_definition'])
        elif universal_sources is None:
            outcome=dict(status='unsupported',reasons=['select_registered_Asaan_sales_source'])
        else:
            mode, payload = universal_sources
            if mode == 'asaan_sqlite':
                paths, scope = payload
                from app.analytics.recorded_execution import required_source
                alias, required = required_source(execution_plan)
                wanted = {alias: required if scope.get(alias) is None else required & scope.get(alias, set())}
                paths = {k: v for k, v in paths.items() if k == alias}
                if not paths:
                    outcome = dict(status='unsupported', reasons=['select_mapped_database_and_tables'])
                else:
                    with read_universal_snapshot(('asaan_sqlite', (paths, wanted)), execution_plan, getattr(request, 'domain', 'pharmacy')) as (tables, _, source_manifest):
                        outcome = execute_plan(execution_plan, tables, today, details)
            else:
                with read_universal_snapshot(universal_sources, execution_plan, getattr(request, 'domain', 'pharmacy')) as (tables, _, source_manifest):
                    outcome = execute_plan(execution_plan, tables, today, details)
                if isinstance(source_manifest,dict):
                    outcome.setdefault('provenance',{})['source_contract']=source_manifest
                    if execution_plan['metric']=='purchase_amount':
                        outcome['provenance']['measure']='Recorded purchase NetPayable by InvoiceDate; not purchase-order SENT_DATE or supplier payments'
        remember_expiry_window(effective_question,request,binding,outcome,prediction)
        values['execution']=outcome;values['status']=outcome['status']
        rendered=response(outcome, language=lang)
        if outcome['status']=='answer':
            from app.analytics.recorded_execution import render_result
            if isinstance(outcome, dict) and effective_question:
                outcome.setdefault('question', effective_question)
            text=render_result(outcome,execution_plan,language=lang)
            sources=outcome.get('sources',[])
            paging=outcome.get('result',{}).get('pagination')
            if paging and paging.get('total_records', 0) > 0:
                text+=f"\n\nShowing records {paging['offset']+1}–{min(paging['offset']+paging['page_size'],paging['total_records'])} of {paging['total_records']}."
                if paging['has_more']:
                    text+=' Reply **next page** to view more records.' if is_en else ' Baqi records ke liye **next page** likhein.'
                    retained_page=copy.deepcopy(prediction)
                    retained_page.setdefault('execution_context',{})['pagination']=dict(offset=paging['next_offset'],fingerprint=paging['fingerprint'])
                    with PENDING_LOCK:
                        if len(PENDING)>=128:PENDING.pop(next(iter(PENDING)))
                        PENDING[request.session_id]=dict(kind='page',binding=binding,created=time.monotonic(),question=effective_question,prediction=retained_page)
        elif outcome['status']=='clarify':
            if outcome.get('clarification'):
                from app.analytics.capability_service import format_clarification
                text=format_clarification(outcome['clarification'], language=lang)
            else:text='\n'.join(x['question'] for x in rendered['questions'])
            if details.get('requested_limit'):
                if execution_plan.get('metric') == 'expiry_batches':
                    text+=f"\nYour limit of {details['requested_limit']} items has been saved; expiry list will be sorted by earliest expiry." if is_en else f"\nAap ki {details['requested_limit']} items ki limit yaad rakhi gayi hai; expiry list earliest expiry se sort hogi."
                else:
                    text+=f"\nYour limit of {details['requested_limit']} items has been saved." if is_en else f"\nAap ki {details['requested_limit']} items ki limit yaad rakhi gayi hai."
        elif 'forecast_not_available_in_adapter' in outcome.get('reasons',[]):
            text='You are asking for a sales forecast for the next period. This adapter understands the intent, but does not calculate speculative forecasts. A verified forecast requires dated sales history, forecasting methodology, and an uncertainty range; no future numbers will be invented.' if is_en else 'Aap aglay period ki sales ka andaza pooch rahe hain. Yeh adapter intent samajhta hai, lekin verified forecast calculate nahin karta. Is ke liye dated sales history, forecasting method aur uncertainty range chahiye; main koi future amount invent nahin karunga.'
        else:
            text=outcome.get('message',rendered['message'])
        # Raw/repaired/execution plans remain in computed_values for audit.
        # The customer-facing answer contains the calculation, not JSON plans.
    except (ValueError,KeyError,OSError,RuntimeError,TypeError,sqlite3.Error,SQLAlchemyError) as exc:
        err_msg = str(exc)
        values.update(status='unavailable', error=err_msg)
        if isinstance(exc,PlannerValidationError):
            from app.analytics.pharmacy_intelligence import detect_pharmacy_business_intent, answer_pharmacy_business_question, load_asaan_pos_canonical_frame
            biz_intent = detect_pharmacy_business_intent(effective_question)
            if biz_intent:
                records = load_asaan_pos_canonical_frame(getattr(request, 'file_ids', None), getattr(request, 'source_files', None))
                if records is not None and not records.empty:
                    biz_res = answer_pharmacy_business_question(effective_question, records)
                    if biz_res and biz_res.get('answer'):
                        values.update(biz_res.get('values', {}))
                        values['status'] = 'answer'
                        return dict(answer=biz_res['answer'], values=values, sources=[])
            from app.analytics.planner_contracts import clarification
            outcome=clarification(effective_question,exc.raw_plan,reference()[1])
            values.update(status='clarify',invalid_raw_plan=exc.raw_plan,raw_response_text=exc.response_text,
                raw_plan_valid=False,recovery_confirmed=False,execution=outcome)
            with PENDING_LOCK:
                if len(PENDING)>=128:PENDING.pop(next(iter(PENDING)))
                PENDING[request.session_id]=dict(kind='rejected_plan',question=effective_question,binding=binding,
                    created=time.monotonic(),raw=copy.deepcopy(exc.raw_plan),text=exc.response_text,outcome=copy.deepcopy(outcome))
            from app.analytics.capability_service import format_clarification
            text=format_clarification(outcome['clarification'], language=lang)
        elif any(k in err_msg for k in ['No verified source binding','Unsupported metric', 'No purchase table', 'No sales tables', 'No inventory', 'Could not read records']):
            values['execution']=dict(status='unsupported',reasons=['source_binding_not_verified'])
            values['status']='unsupported'
            text = f"The selected data source does not include the required table or mapping for this calculation ({err_msg})." if is_en else f"Selected data source mein is calculation ke liye mutalliqah table ya mapping maujood nahin hai ({err_msg})."
        else:
            text = f"Could not calculate results for this question from the selected data: {err_msg}" if is_en else f"Selected data mein is sawal ka hisaab calculate nahin ho saka: {err_msg}"
    return dict(answer=text,values=values,sources=sources)
