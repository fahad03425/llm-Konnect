"""Validate approved relational bindings without assuming physical names.

Approval supplies meaning; profiling establishes cardinality and coverage. Neither
column similarity nor a successful join establishes business meaning.
"""
from copy import deepcopy

REFERENCE_ROLES={('lines','invoice_id'):'headers',('purchase_lines','invoice_id'):'purchase_headers',
                 ('lines','product_id'):'products',('purchase_lines','product_id'):'products',
                 ('batches','product_id'):'products',('purchase_headers','supplier_id'):'suppliers',
                 ('headers','customer_id'):'customers'}


def validate_profile(profile):
    if not isinstance(profile, dict) or not profile:
        raise ValueError('Empty semantic role profile')
    for role, spec in profile.items():
        if not isinstance(spec, dict) or not spec.get('table') or not spec.get('key'):
            raise ValueError('Invalid semantic relation: '+role)
        fields=spec.get('fields', {})
        if not isinstance(fields,dict) or not all(isinstance(k,str) and isinstance(v,str) and v for k,v in fields.items()):
            raise ValueError('Invalid semantic fields: '+role)
        if fields.get('id') != spec['key']:
            raise ValueError('Semantic identity must bind the approved key: '+role)
        if not isinstance(spec.get('links',[]),list) or not isinstance(spec.get('inherit',{}),dict):
            raise ValueError('Invalid relationships or inheritance: '+role)
        child_columns=[]
        for link in spec.get('links', []):
            if not isinstance(link,(list,tuple)) or len(link)!=3 or link[1] not in profile:
                raise ValueError('Invalid semantic relationship: '+role)
            child, parent, target=link
            if child in child_columns:raise ValueError('Ambiguous repeated relationship field: '+role)
            child_columns.append(child)
            if child not in fields.values() or target not in profile[parent]['fields'].values():
                raise ValueError('Relationship columns must be explicitly mapped: '+role)
        for field, binding in spec.get('inherit', {}).items():
            if field in {'id','source_file','source_row'}:
                raise ValueError('Cannot inherit identity or provenance: '+role+'.'+field)
            if not isinstance(binding,(list,tuple)) or len(binding)!=2 or binding[0] not in profile:
                raise ValueError('Invalid inherited field: '+role+'.'+field)
            parent, parent_field=binding
            if parent_field not in profile[parent]['fields']:
                raise ValueError('Unmapped inherited field: '+role+'.'+field)
            if sum(link[1]==parent for link in spec.get('links', []))!=1:
                raise ValueError('Inheritance requires one explicit relationship: '+role+'.'+field)


def bind_relationships(relations, profile):
    """Return a copy with only explicitly approved inheritance; never multiply rows."""
    validate_profile(profile)
    output=deepcopy(relations); evidence=[]
    for role, rows in output.items():
        spec=profile[role]
        for child_column, parent, target_column in spec.get('links', []):
            if parent not in output:
                if any(binding[0]==parent for binding in spec.get('inherit', {}).values()):
                    raise ValueError('Inherited context outside selected scope: '+parent)
                continue
            child_fields=[k for k,v in spec['fields'].items() if v==child_column]
            target_fields=[k for k,v in profile[parent]['fields'].items() if v==target_column]
            child_field=next((f for f in child_fields if REFERENCE_ROLES.get((role,f))==parent),child_fields[0])
            target_field=target_fields[0]
            index={}
            for row in output[parent]:
                value=row.get(target_field)
                if value is None or value in index:
                    raise ValueError('Missing/duplicate relationship target: '+parent+'.'+target_field)
                index[value]=row
            missing=sum(row.get(child_field) is None for row in rows)
            unmatched=sum(row.get(child_field) is not None and row[child_field] not in index for row in rows)
            evidence.append(dict(child=role,parent=parent,child_field=child_field,target_field=target_field,
                                 rows=len(rows),null_keys=missing,unmatched_keys=unmatched,cardinality='many_to_one'))
            if unmatched:
                raise ValueError('Unmatched relationship keys: '+role+' -> '+parent+': '+str(unmatched))
            for field, (source, source_field) in spec.get('inherit', {}).items():
                if source!=parent:continue
                for row in rows:
                    target=index.get(row.get(child_field))
                    value=target.get(source_field) if target else None
                    if row.get(field) is not None and row[field]!=value:
                        raise ValueError('Conflicting inherited context: '+role+'.'+field)
                    row[field]=value
            if REFERENCE_ROLES.get((role,child_field))==parent and target_field!='id':
                for row in rows:
                    original=row.get(child_field);target=index.get(original)
                    if target is not None:
                        row.setdefault('source_reference_keys',{})[child_field]=original
                        row[child_field]=target['id']
                evidence[-1]['canonical_identity_translation']=True
    return output, evidence
