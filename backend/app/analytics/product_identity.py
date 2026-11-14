"""Exact, explicitly configured product identity resolution over semantic roles.

No question text, physical database names, fuzzy matching, inferred crosswalks or
unit conversions enter this module. Applying rules is separate from auditing.
"""
import copy
import unicodedata
from collections import Counter
from decimal import Decimal

ROLES={'lines','purchase_lines','batches'}


def token(value,normalization='exact'):
    if value is None or isinstance(value,bool):return None
    if isinstance(value,str):
        if not value.strip():return None
        if normalization=='label':value=' '.join(unicodedata.normalize('NFC',value).casefold().split())
        return ('text',value)
    if isinstance(value,(int,float,Decimal)):
        number=Decimal(str(value))
        return ('number',number) if number.is_finite() else None
    raise ValueError('Identity fields must contain scalar identifiers')


def key(row,fields,normalization):
    values=tuple(token(row.get(field),normalization) for field in fields)
    return values if all(value is not None for value in values) else None


def audit_product_references(dataset):
    products=dataset.relations.get('products',[])
    catalog={token(p.get('id')) for p in products if token(p.get('id')) is not None}
    roles={}
    for role in ROLES:
        if role not in dataset.relations:continue
        counts=Counter()
        for row in dataset.relations[role]:
            identity=token(row.get('product_id'))
            status='missing_reference' if identity is None else 'catalog_not_selected' if not products else 'catalog_reference_present' if identity in catalog else 'unknown_reference'
            counts[status]+=1
        roles[role]=dict(rows=len(dataset.relations[role]),counts=dict(counts),
                         complete_catalog_reference_coverage=bool(dataset.relations[role]) and counts['catalog_reference_present']==len(dataset.relations[role]))
    return dict(version=1,roles=roles,qualification='Reference membership only; source-approved joins establish meaning. No cross-catalog link is inferred.')


def validate_rules(rules):
    if not isinstance(rules,list):raise ValueError('Identity rules must be an explicitly approved list')
    for rule in rules:
        if not isinstance(rule,dict) or set(rule)-{'source_role','source_fields','target_fields','method','constraints'}:
            raise ValueError('Invalid product identity rule')
        if rule.get('source_role') not in ROLES or rule.get('method') not in {'identifier','label'}:
            raise ValueError('Unknown identity role or method')
        source=rule.get('source_fields');target=rule.get('target_fields')
        if not isinstance(source,list) or not isinstance(target,list) or not source or len(source)!=len(target) or not all(isinstance(x,str) and x for x in source+target):
            raise ValueError('Identity rules require equally sized field lists')
        constraints=rule.get('constraints',[])
        if not isinstance(constraints,list) or any(not isinstance(pair,(list,tuple)) or len(pair)!=2 or not all(isinstance(x,str) and x for x in pair) for pair in constraints):
            raise ValueError('Invalid identity compatibility constraints')
        if rule['method']=='label' and not {('unit','unit'),('pack_size','pack_size')}<=set(map(tuple,constraints)):
            raise ValueError('Label rules require explicit native-unit and pack-size compatibility')


def apply_approved_rules(dataset,rules):
    """Apply caller-approved rules to a copy. This function never approves rules.

    Identifier evidence takes precedence over label fallback. Matching independent
    identifiers must agree; duplicate labels never select the first product.
    Known canonical references are never overwritten by contradictory evidence.
    """
    validate_rules(rules)
    result=copy.deepcopy(dataset);products=result.relations.get('products',[])
    if rules and not products:raise ValueError('Select the approved product catalog before applying identity rules')
    catalog={token(p.get('id')):p for p in products}
    if products and (None in catalog or len(catalog)!=len(products)):raise ValueError('Product catalog requires unique nonempty identifiers')
    indexes=[]
    for rule in rules:
        index={}
        for product in products:
            value=key(product,rule['target_fields'],'label' if rule['method']=='label' else 'exact')
            if value is not None:index.setdefault(value,set()).add(token(product['id']))
        indexes.append((rule,index))
    summaries={}
    for role in ROLES:
        relevant=[(rule,index) for rule,index in indexes if rule['source_role']==role]
        if not relevant:continue
        counts=Counter()
        for row in result.relations.get(role,[]):
            existing=token(row.get('product_id'));known=existing in catalog and existing is not None
            resolved=None;reason='unmatched';method=None
            for tier in ['identifier','label']:
                if known and tier=='label':break
                evidence=[]
                for rule,index in relevant:
                    if rule['method']!=tier:continue
                    value=key(row,rule['source_fields'],'label' if tier=='label' else 'exact')
                    candidates=index.get(value,set()) if value is not None else set()
                    if not candidates:continue
                    compatible={pid for pid in candidates if all(token(row.get(a),'label') is not None and token(row.get(a),'label')==token(catalog[pid].get(b),'label') for a,b in rule.get('constraints',[]))}
                    if not compatible:reason='incompatible_attributes';continue
                    evidence.append(compatible)
                if evidence:
                    agreed=set.intersection(*evidence)
                    if len(agreed)==1:resolved=next(iter(agreed));method=tier
                    else:reason='conflicting_identifiers' if not agreed else 'ambiguous'
                    break
            if known:
                if resolved is not None and existing!=resolved:raise ValueError('Approved identity rule conflicts with an existing canonical product reference')
                if reason=='conflicting_identifiers':raise ValueError('Approved identity rules disagree')
                counts['existing_reference_preserved']+=1;continue
            if resolved is not None and (existing is None or method=='identifier'):
                if existing is not None:row.setdefault('source_reference_keys',{})['product_id']=row['product_id']
                row['product_id']=catalog[resolved]['id']
                row['product_identity_method']='approved_'+method
                counts['resolved_'+method]+=1
            else:counts[reason]+=1
        summaries[role]=dict(rows=len(result.relations.get(role,[])),counts=dict(counts))
    result.evidence['product_identity_resolution']=dict(version=1,rules=copy.deepcopy(rules),roles=summaries,
        qualification='Exact configured identity only; recorded units, costs and quantities are unchanged')
    result.evidence['product_identity']=audit_product_references(result)
    return result
