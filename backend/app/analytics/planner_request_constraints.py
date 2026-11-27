"""Explicit request constraints for local execution, never raw-model rescoring."""
import copy
import re


def is_pure_greeting(question):
    q=' '.join(re.sub(r'[^\w\s]',' ',question.casefold()).split())
    if q in {'hi','hello','hey','hiya','hy','hello there','hi there','hey there',
        'good morning','good afternoon','good evening','salam','assalam o alaikum',
        'assalamu alaikum','assalam alaikum','asalam o alaikum','thanks','thank you',
        'shukriya','how are you','kaise ho','kese ho','kya haal hai'}:
        return True
    greeting_pattern = (
        r'^(?:(?:hi|hello|hey|hiya|hy|salam|as+alam\s*(?:o|u)?\s*alaikum|good\s+(?:morning|afternoon|evening|day)|thanks|thank\s+you|shukriya)'
        r'(?:\s+(?:there|bhai|bro|dear|dost|sir|madam|ji|janab|yaar|friend))?\s*)*'
        r'(?:(?:aap|ap|tum|tm|tu|tumhara|tmhara|apka|aapka|bhai|sir|ji)?\s*'
        r'(?:(?:kaise|kese|kaisy|kesy)\s+(?:ho|hain|hen|hai)|(?:kya|kia)\s+(?:haal|hal)(?:\s+chaal)?(?:\s+(?:hai|he|hain|hen))?|how\s+are\s+you(?:\s+doing)?|how\s+is\s+it\s+going))?$'
    )
    return bool(q) and bool(re.fullmatch(greeting_pattern, q))


_NUMBER_WORDS = {
    'ek': 1, 'aik': 1, 'one': 1,
    'do': 2, 'two': 2,
    'teen': 3, 'three': 3,
    'char': 4, 'chaar': 4, 'four': 4,
    'panch': 5, 'paanch': 5, 'five': 5,
    'chay': 6, 'che': 6, 'six': 6,
    'saat': 7, 'seven': 7,
    'aath': 8, 'eight': 8,
    'nau': 9, 'nine': 9,
    'das': 10, 'ten': 10,
}


def explicit_relative_days_ago(question):
    """Detect single-day relative past references like 'parsu'/'parso'/'parson' or '2 din pehle'."""
    q = ' '.join(re.sub(r'[^\w\s]', ' ', question.casefold()).split())
    if re.search(r'\b(?:parson|parso|parsu|day\s+before\s+yesterday)\b', q):
        return 2
    if re.search(r'\b(?:tarson|tarso|tarsu)\b', q):
        return 3
    m = re.search(
        r'(?<!pichlay\s)(?<!pichle\s)(?<!last\s)(?<!past\s)\b(\d{1,3}|ek|aik|one|do|two|teen|three|char|chaar|four|panch|paanch|five|chay|che|six|saat|seven|aath|eight|nau|nine|das|ten)\s+(?:din|days?|roz)\s+(?:pehle|pehl[ay]|pehlay|qabl|ago|before)\b(?!\s*(?:se|tak|to|from|wali|wale|wala))',
        q,
    )
    if m:
        token = m.group(1)
        days = int(token) if token.isdigit() else _NUMBER_WORDS.get(token)
        if days and 1 <= days <= 3660:
            return days
    return None


def expiry_constraints(question,plan):
    p=copy.deepcopy(plan);details={};changes=[]
    if p.get('metric')!='expiry_batches' and not (p.get('metric')=='stock_quantity' and p.get('filters',{}).get('expiry')=='near'):
        return p,details,changes,None
    q=' '.join(question.casefold().split())
    limits={int(m[1]) for m in re.finditer(r'\b(?:top|first)\s+(\d{1,4})\b',q)}
    limits.update(int(m[1]) for m in re.finditer(r'\b(\d{1,4})\s+(?:dawaiyan|dawaian|dawaiyaan|dawain|medicines|products|items|batches)\b',q))
    horizons={int(m[1]) for m in re.finditer(r'\b(?:agle|agley|aglay|agly|agla|next)\s+(\d{1,4})\s+(?:din|days)\b',q)}
    if len(limits)>1 or len(horizons)>1:return p,details,changes,'conflicting_request_constraints'
    if limits:
        limit=limits.pop();details['requested_limit']=limit
        if not 1<=limit<=100:return p,details,changes,'requested_limit_out_of_range'
        if 'limit' in p['filters'] and p['filters']['limit']!=limit:return p,details,changes,'request_limit_conflict'
        if 'limit' not in p['filters']:p['filters']['limit']=limit;changes.append('explicit_request_limit')
    if horizons:
        horizon=horizons.pop();details['requested_horizon_days']=horizon
        if not 1<=horizon<=3660:return p,details,changes,'requested_horizon_out_of_range'
        if 'expiry_within_days' in p['filters'] and p['filters']['expiry_within_days']!=horizon:
            return p,details,changes,'request_horizon_conflict'
        if 'expiry_within_days' not in p['filters']:
            p['filters']['expiry_within_days']=horizon;changes.append('explicit_request_expiry_window')
    mode=p.get('filters',{}).get('expiry')
    if mode in {'expired','earliest'} or p.get('filters',{}).get('batches')=='multiple':
        if horizons or details.get('requested_horizon_days'):
            return p,details,changes,'request_horizon_conflict'
        if mode in {'expired','earliest'} and p['time']=='now' and p['scope']=='own' and p['operation']=='list' and not p['group'] and not set(p['filters'])-{'product','positive_stock','expiry','limit','distinct','batches','ranking'}:
            # Expired means expiry strictly before today; earliest means
            # nonexpired stock ordered by date. Neither requires a horizon.
            # Other missing facts (entity, unit, threshold, etc.) stay missing.
            p['needs']=[n for n in p['needs'] if n not in {'definition','time_boundary'}]
            details['expiry_contract']=dict(version=1,mode=mode,boundary='expiry < today' if mode=='expired' else 'expiry >= today')
            changes.append('defined_current_stock_expiry_contract')
        details.update(ordering='earliest expiry first',display_grain='stock_records')
        if re.search(r'\b(?:dawaiyan|dawaian|dawaiyaan|dawain|medicines|products)\b',q):details['display_grain']='distinct_products_with_matching_stock_records'
        return p,details,changes,None
    # Preserve the requested count even if the model forgot the expiry
    # predicate. Do not turn a malformed meaning into an executable list.
    if p['filters'].get('expiry') is None and details.get('requested_horizon_days') and re.search(r'\bexpir\w*\b',q) and not set(p['filters'])-{'positive_stock','product','limit','expiry_within_days'}:
        p['filters']['expiry']='near';changes.append('explicit_future_expiry_predicate')
    if p['filters'].get('expiry')!='near':
        return p,details,changes,'expiry_predicate_requires_review'
    if p['time'].startswith('next_days:') and details.get('requested_horizon_days'):
        horizon=details['requested_horizon_days']
        if p['time']!=f'next_days:{horizon}':return p,details,changes,'request_horizon_conflict'
        p['time']='now';changes.append('explicit_expiry_window_on_current_snapshot')
    # Source policy defines near as the positive-stock interval [today,today+N].
    # Only that expiry-window definition may be resolved by explicit N.
    if p['filters'].get('expiry_within_days') and 'definition' in p['needs']:
        p['needs']=[n for n in p['needs'] if n!='definition'];changes.append('configured_near_expiry_definition')
    if p['filters'].get('expiry_within_days') and 'time_boundary' in p['needs']:
        p['needs']=[n for n in p['needs'] if n!='time_boundary'];changes.append('explicit_expiry_time_boundary')
    details['ordering']='earliest expiry first, stock-record ID breaks ties'
    if re.search(r'\b(?:dawaiyan|dawaian|dawaiyaan|dawain|medicines|products)\b',q):
        details['display_grain']='distinct_products_with_matching_stock_records'
    else:details['display_grain']='stock_records'
    return p,details,changes,None


def is_all_records_reply(question):
    q = " ".join(question.casefold().strip(" .!?").split())
    return q in {"all", "all time", "entire history", "overall", "sari", "tamam", "sab", "pura record", "saray records"} or bool(
        re.fullmatch(r"(?:(?:for|across) )?(?:all|tamam)(?: selected)? records?", q)
    )


def explicit_period(question):
    """Admit only unambiguous reporting periods; do not erase narrower windows."""
    q=' '.join(question.casefold().split())
    if is_all_records_reply(q):return 'all'
    if re.search(r'\b(?:pehli|pahli|1)\s+tareekh\s+se\s+(?:aaj|ab)\s+tak\b',q):return 'current_month'
    days_ago=explicit_relative_days_ago(question)
    if days_ago is not None:return f'days_ago:{days_ago}'
    if re.search(r'\b(?:yestarday|yesterady|yestreday|ysterday)\b',q):return 'yesterday'
    m_first_days=re.search(r'\b(?:is|current|this)\s+(?:maheen[ae]|mahin[ae]|month)\s+ke\s+(?:pehl[eiy]|pehlay|shuru\s+ke)\s+(\d{1,2})\s+(?:din|days?)\b|\bfirst\s+(\d{1,2})\s+days?\s+of\s+(?:this|current)\s+month\b',q)
    if m_first_days:
        d=int(m_first_days.group(1) or m_first_days.group(2))
        if 1<=d<=31:return f'current_month_first_days:{d}'
    m_prev_day=re.search(r'\b(?:pichle|pichlay|last|previous)\s+(?:maheen[ae]|mahin[ae]|month)\s+ki\s+(\d{1,2})\s+(?:tareekh|tarikh|date)\b',q)
    if m_prev_day:
        d=int(m_prev_day.group(1))
        if 1<=d<=31:return f'previous_month_day:{d}'
    if re.search(r'\b(?:pichle|pichlay|last|previous)\s+(?:maheen[ae]|mahin[ae]|month)\b',q) and not re.search(r'\b(?:muqabl|versus|vs|compare|din|days|tareekh|date|pehl[eiy]|pehlay|aakhri|shuru)\b',q):
        return 'previous_month'
    if re.search(r'\b(?:is|current|this)\s+(?:maheen[ae]|mahin[ae]|month)\b',q) and not re.search(r'\b(?:muqabl|versus|vs|compare|pehl[eiy]|pehlay|first|tareekh|date|aakhri|shuru|din|days)\b',q):
        return 'current_month'
    num_words = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8, 'nine': 9, 'ten': 10, 'ek': 1, 'aik': 1, 'do': 2, 'teen': 3, 'char': 4, 'chaar': 4, 'paanch': 5, 'chhe': 6, 'saat': 7, 'aath': 8, 'nau': 9, 'das': 10, 'bees': 20}
    m_years = re.search(r'\b(?:(?:pichle|pichlay|last|past)\s+)?(\d{1,2}|one|two|three|four|five|ten|ek|aik|do|teen|char|chaar|paanch|das|bees)?\s*(?:saal|years?|baras)\b', q)
    if m_years:
        raw_val = m_years.group(1)
        cnt = int(raw_val) if raw_val and raw_val.isdigit() else num_words.get(raw_val, 1)
        return f'last_days:{cnt * 365}'
    m_months = re.search(r'\b(?:pichle|pichlay|last|past)\s+(\d{1,2}|one|two|three|four|five|ten|ek|aik|do|teen|char|chaar|paanch|das|bees)\s*(?:maheen[ae]|mahin[ae]|months?)\b', q)
    if m_months:
        raw_val = m_months.group(1)
        cnt = int(raw_val) if raw_val and raw_val.isdigit() else num_words.get(raw_val, 1)
        return f'last_days:{cnt * 30}'
    m_rolling=re.search(r'\b(?:(?:pichle|pichlay|last|past)\s+)?(\d{1,4})\s*(?:din|days?)\b',q)
    if m_rolling and not re.search(r'\b(?:agle|aglay|next|expiry|overdue)\b',q):
        return f'last_days:{int(m_rolling.group(1))}'
    from training.roman_urdu_planner.fine_tuned_chat.reference.v8_temporal_parser import parse_time
    parsed=parse_time(question)
    if parsed and (parsed['code'] in {'today','yesterday','current_month','previous_month','current_week','previous_week','current_quarter','year_to_date','previous_week_to_now'} or parsed['code'].startswith(('last_days:','current_month_first_days:','previous_weekday:','previous_month_day:','same_day_months_ago:','month_day_range:'))):
        return parsed['code']
    if re.search(r'\b(?:all\s+time|all[- ]time|overall|in\s+total|total\s+sales|total\s+revenue|total\s+discount|total\s+tax|tax\s+have\s+i\s+collected|have\s+been\s+made|have\s+i\s+given|kul\s+sales|tamam\s+sales|saari\s+sales|best[- ]selling|worst[- ]selling|most\s+revenue|sells?\s+the\s+most|never\s+been\s+sold|average\s+transaction|ever|so\s+far)\b', q) and not re.search(r'\b(?:today|yesterday|month|week|quarter|year|days?|din)\b', q):
        return 'all'
    return None


def execution_constraints(question,plan):
    p,details,changes,conflict=expiry_constraints(question,plan)
    if conflict:return p,details,changes,conflict
    q=' '.join(question.casefold().split())
    if p['scope']=='own' and p['metric']=='order_status' and re.search(r'\b(?:jaldi\s+khatam|running\s+out|khatam\s+hone\s+wali)\b',q):
        p['metric']='stock_quantity';p['operation']='list';p['time']='now';p['group']=[]
        p['filters']={'stock':'low'};p['needs']=[];changes.append('explicit_running_out_stock_intent')
    if p['metric'] in {'invoice_amount','invoice_count','sales_line_amount','sold_quantity','purchase_amount','discount_amount','tax_collected','customer_count'}:
        requested=explicit_period(question)
        days_ago=explicit_relative_days_ago(question)
        if days_ago is not None and requested==f'days_ago:{days_ago}' and p['time'] in {'unspecified',f'last_days:{days_ago}','yesterday'}:
            p['time']=requested;p['needs']=[n for n in p['needs'] if n!='time']
            changes.append('explicit_days_ago_period')
        elif requested=='yesterday' and p['time']=='last_days:1':
            p['time']='yesterday';p['needs']=[n for n in p['needs'] if n!='time']
            changes.append('explicit_yesterday_period')
        elif requested and requested.startswith('current_month_first_days:') and p['time']==f"last_days:{requested.split(':')[1]}":
            p['time']=requested;p['needs']=[n for n in p['needs'] if n!='time']
            changes.append('explicit_month_first_days_period')
        elif requested and p['time'] not in {'unspecified',requested}:
            return p,dict(details,requested_period=requested),changes,'explicit_time_conflict'
        elif requested and p['time'] in {'unspecified',requested}:
            if p['time']=='unspecified':
                p['time']=requested
                changes.append('explicit_reporting_period')
            if 'time' in p['needs']:
                p['needs']=[n for n in p['needs'] if n!='time']
                if 'explicit_reporting_period' not in changes:
                    changes.append('resolved_time_need_cleared')
    if (
        p['time'] not in {'unspecified','past_three_days_unspecified','last_time','previous_occurrence'}
        and 'time' in p['needs']
        and not re.search(r'\b(?:period\s+nahi|unspecified|missing)\b', q)
    ):
        p['needs']=[n for n in p['needs'] if n!='time']
        changes.append('resolved_time_need_cleared')
    if p['scope']=='own' and p['metric']=='product_lookup' and p['operation']=='list' and 'entity' in p['needs']:
        p['needs']=[n for n in p['needs'] if n!='entity']
        changes.append('catalog_list_lookup_no_entity_need')
    if (
        p['scope']=='own'
        and p['metric']=='invoice_amount'
        and p['operation']=='sum'
        and p['filters'].get('discount')=='positive'
        and re.search(r'\b(?:how\s+much\s+discount|total\s+discount|discount\s+amount|kitna\s+discount|kitne\s+rupay\s+ka\s+discount)\b', q)
        and not re.search(r'\b(?:bills?|invoices?|parchiyan)\b', q)
    ):
        p['metric']='discount_amount'
        p['filters'].pop('discount',None)
        p['needs']=[n for n in p['needs'] if n!='definition']
        changes.append('explicit_discount_amount_sum')
    # Count and ordering are output constraints, independent of the source
    # layout. They must not be lost merely because the model omitted them.
    if (
        p['scope'] == 'own'
        and p['metric'] in {'sales_line_amount', 'invoice_amount'}
        and not p['group']
        and not p['filters']
        and (
            re.search(r'\b(?:how many|number of|count of)\s+(?:total\s+)?(?:sales|invoices|bills|transactions)\b', q)
            or re.search(r'\b(?:kitne|kitni|kitnay)\s+(?:total\s+)?(?:bills?|invoices?|transactions?|parchiyan)\b', q)
        )
        and not re.search(r'\b(?:amount|revenue|rupees?|rs|pkr|raqam|value|worth|products?|medicines?|items?|units?|packs?|tablets?)\b', q)
    ):
        p['metric'] = 'invoice_count'
        p['operation'] = 'count'
        p['needs'] = [n for n in p['needs'] if n != 'definition']
        changes.append('explicit_sales_count_intent')
    # Prevent unrequested per-product breakdown when user asks for overall sales total
    if (
        p['scope'] == 'own'
        and p['metric'] in {'sales_line_amount', 'invoice_amount'}
        and p['operation'] == 'sum'
        and p['group'] == ['product']
        and not p['filters']
        and re.search(r'\b(?:kitni|kitna|total|what\s+were|how\s+much)\b.*\b(?:sales?|revenue)\b|\b(?:sales?|revenue)\b.*\b(?:kitni|kitna|total)\b', q)
        and not re.search(r'\b(?:wise|hisaab|hisab|mutabiq|har|each|per|by|alag|breakdown|list|fehrist|detail|kaun|kon|konsi|kaunsi|which|top|best|most|least|sab\s+se|product|medicine|dawa|dawai|dawaiyan|item)\b', q)
    ):
        p['group'] = []
        p['metric'] = 'invoice_amount'
        p['needs'] = [n for n in p['needs'] if n != 'definition']
        changes.append('explicit_overall_sales_total')
    if (
        p['scope'] == 'own'
        and p['metric'] in {'sales_line_amount', 'invoice_amount'}
        and p['operation'] == 'sum'
        and not p['group']
        and not p['filters']
        and 'definition' in p['needs']
        and re.search(r'\b(?:kitni|kitna|total|what\s+were|how\s+much)\b.*\b(?:sales?|revenue)\b|\b(?:sales?|revenue)\b.*\b(?:kitni|kitna|total)\b', q)
        and not re.search(r'\b(?:billing)\b', q)
    ):
        p['metric'] = 'invoice_amount'
        p['needs'] = [n for n in p['needs'] if n != 'definition']
        changes.append('explicit_sales_total_definition')
    # Purchased quantity / units bought intent
    if (
        p['scope'] == 'own'
        and p['metric'] in {'sold_quantity', 'purchase_amount'}
        and p['operation'] == 'sum'
        and (
            re.search(r'\b(?:how\s+many|kitni|kitne|kitnay|total)\s+(?:units?|packs?|quantities|quantity|items?|tablets?|strips?|bottles?)\b.*\b(?:buy|bought|purchase[d]?|khareed\w*|mangwa\w*)\b', q)
            or re.search(r'\b(?:buy|bought|purchase[d]?|khareed\w*|mangwa\w*)\b.*\b(?:kitni|kitne|kitnay|how\s+many)\s+(?:units?|packs?|quantities|quantity|items?|tablets?|strips?|bottles?)\b', q)
        )
    ):
        p['metric'] = 'purchase_amount'
        p['group'] = []
        p['needs'] = [n for n in p['needs'] if n != 'definition']
        details['calculation_kind'] = 'purchased_quantity'
        details['purchase_basis'] = 'order_total'
        changes.append('explicit_purchased_quantity_intent')
    if p['scope']=='own' and p['metric']=='discount_amount' and p['operation']=='sum':
        if p['filters'].get('discount')=='positive':
            p['filters'].pop('discount',None)
            changes.append('canonical_positive_discount_sum')
        if re.search(r'\b(?:discount)\b',q) and not re.search(r'\b(?:unrecorded|extra)\b',q):
            details['discount_basis']='recorded_component'
    if re.search(r'\b(?:top|first)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten|twenty)\b', q) and p.get('operation') == 'list' and p['metric'] != 'expiry_batches':
        p['operation'] = 'rank'
        if 'ranking' not in p.get('filters', {}):
            p.setdefault('filters', {})['ranking'] = 'highest'
        changes.append('top_n_promoted_list_to_rank')
    if p['scope']=='own' and p['operation'] in {'rank','list','sum','count','average'} and p['group']:
        words={'one':1,'two':2,'three':3,'four':4,'five':5,'six':6,'seven':7,'eight':8,'nine':9,'ten':10}
        counts={int(m[1]) if m[1].isdigit() else words[m[1]] for m in re.finditer(r'\b(?:top|first)\s+(\d{1,4}|one|two|three|four|five|six|seven|eight|nine|ten)\b',q)}
        if len(counts)>1:return p,details,changes,'conflicting_request_limits'
        if counts:
            limit=counts.pop()
            if not 1<=limit<=100:return p,details,changes,'requested_limit_out_of_range'
            if p['operation'] not in {'rank','list'}:return p,details,changes,'requested_ranking_requires_plan_confirmation'
            if 'limit' in p['filters'] and p['filters']['limit']!=limit:return p,details,changes,'request_limit_conflict'
            p['filters']['limit']=limit;details['requested_limit']=limit;changes.append('explicit_grouped_output_limit')
        highest=bool(re.search(r'\b(?:descending|highest first|largest first|sab se (?:bari|bara|barray) pehle)\b',q))
        lowest=bool(re.search(r'\b(?:ascending|lowest first|smallest first|sab se (?:choti|chota) pehle)\b',q))
        if highest and lowest:return p,details,changes,'conflicting_request_order'
        if highest or lowest:
            direction='highest' if highest else 'lowest'
            if p['filters'].get('ranking') not in {None,direction}:return p,details,changes,'request_order_conflict'
            details['requested_output_order']=direction;changes.append('explicit_grouped_output_order')
    return p,details,changes,None
