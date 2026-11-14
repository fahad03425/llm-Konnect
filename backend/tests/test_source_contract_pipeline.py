"""Isolated encrypted uploads through confirmation, ingestion and calculation."""
import io
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from app.connectors.csv_excel import CSVConnector,ExcelConnector
from app.schema.normalize import parse_source_number,parse_source_date

@pytest.fixture
def pipeline(tmp_path,monkeypatch):
    from app.main import app
    from app.api import routes,kb,files,analytics
    from app.core.config import settings
    from app.ingestion.registry import FileRegistry
    from app.security import crypto
    uploads=tmp_path/'uploads';uploads.mkdir()
    registry=FileRegistry(str(tmp_path/'registry.db'))
    monkeypatch.setattr(settings,'storage_dir',str(tmp_path/'storage'))
    monkeypatch.setattr(settings,'encryption_enabled',True)
    monkeypatch.setattr(crypto,'get_vault_key',lambda:b'1'*32)
    for module in [routes,kb,files]:monkeypatch.setattr(module,'file_registry',registry)
    monkeypatch.setattr(files,'get_base_dirs',lambda:(str(tmp_path),str(uploads),str(tmp_path),str(tmp_path)))
    monkeypatch.setattr(registry,'find_duplicate',lambda *args:None)
    store=Mock();store.add_dataframe.return_value=SimpleNamespace(total_chunks=2,model_dump=lambda:{'total_chunks':2})
    monkeypatch.setattr(kb,'_kb',store);monkeypatch.setattr(files,'_kb',store)
    analytics._df_cache.clear();files._active_tasks.clear()
    yield TestClient(app),registry,store,files
    analytics._df_cache.clear();files._active_tasks.clear()

@pytest.mark.parametrize('extension',['csv','xlsx'])
def test_identifiers_and_numeric_measures_survive_read(tmp_path,extension):
    path=tmp_path/('ids.'+extension)
    frame=pd.DataFrame({'UnknownKey':['00123','00456'],'OpaqueReference':['12345678901234567890','12345678901234567891'],'invoice_id':['00001','00002'],'amount':[10,20]})
    if extension=='csv':frame.to_csv(path,index=False);loaded=CSVConnector(str(path)).fetch()
    else:frame.to_excel(path,index=False);loaded=ExcelConnector(str(path)).fetch()
    assert loaded.UnknownKey.tolist()==['00123','00456']
    assert loaded.invoice_id.tolist()==['00001','00002']
    assert loaded.OpaqueReference.tolist()==['12345678901234567890','12345678901234567891']
    assert loaded.amount.tolist()==[10,20]

def workbook():
    buffer=io.BytesIO()
    with pd.ExcelWriter(buffer,engine='openpyxl') as writer:
        pd.DataFrame({'Medicine':['Panadol'],'Doc':['WRONG'],'When':['2026-01-01'],'Total':['999.00']}).to_excel(writer,sheet_name='Cover',index=False)
        pd.DataFrame({'Medicine':['Panadol','Brufen'],'Doc':['00001','00002'],'When':['04/05/2026','05/05/2026'],'Total':['1.234,56','20,00']}).to_excel(writer,sheet_name='Reviewed',index=False)
    return buffer.getvalue()

def confirm(client,path,**kw):
    payload=dict(file_path=path,domain='pharmacy',sheet_name='Reviewed',mapping={'Medicine':'description','Doc':'invoice_id','When':'date','Total':'invoice_total'},
                 source_options={'date_format':'day_first','number_format':'comma_decimal','record_kind':'purchases'})
    return client.post('/api/sources/mapping/confirm',json=dict(payload,**kw))


def test_file_analytics_review_preview_and_persisted_grain(pipeline):
    client,registry,store,files=pipeline
    uploaded=client.post('/api/files/upload',files={'file':('grain.csv',b'Medicine,Doc,When,Total\nPanadol,00001,2026-10-22,12.5\n')})
    path=uploaded.json()['file_path']
    body=dict(file_path=path,domain='pharmacy',mapping={'Medicine':'description','Doc':'invoice_id','When':'date','Total':'invoice_total'},
              source_options={'record_kind':'sales','record_grain':'sales_invoice','date_format':'iso'})
    from app.schema.source_contract import get_contract
    preview=client.post('/api/sources/mapping/analytics-preview',json=body)
    assert preview.status_code==200,preview.text
    assert preview.json()['grain_reviewed'] is True
    assert get_contract(path,'pharmacy') is None
    saved=client.post('/api/sources/mapping/confirm',json=body)
    assert saved.status_code==200,saved.text
    contract=get_contract(path,'pharmacy')
    assert contract['options']['record_grain']=='sales_invoice'
    assert contract['analytics_review']['readiness']['metrics']['invoice_amount']['status']=='prerequisites_present'
    bad=dict(body,source_options={'record_kind':'sales','record_grain':'inventory_batch'})
    assert client.post('/api/sources/mapping/confirm',json=bad).status_code==400
    assert get_contract(path,'pharmacy')==contract

@pytest.mark.parametrize('extension',['xlsx','csv'])
def test_encrypted_upload_sheet_and_formats_roundtrip(pipeline,monkeypatch,extension):
    client,registry,store,files=pipeline
    content=workbook() if extension=='xlsx' else b'Medicine,Doc,When,Total\nPanadol,00001,04/05/2026,"1.234,56"\nBrufen,00002,05/05/2026,"20,00"\n'
    upload=client.post('/api/files/upload',files={'file':('reviewed.'+extension,content)})
    assert upload.status_code==200,upload.text
    path=upload.json()['file_path']
    from app.security.crypto import is_encrypted_file
    assert is_encrypted_file(path)
    sheet='Reviewed' if extension=='xlsx' else None
    response=confirm(client,path,sheet_name=sheet);assert response.status_code==200,response.text
    assert response.json()['data_preview'][0]['invoice_id']=='00001'
    request=dict(file_path=path,domain='pharmacy')
    preview=client.post('/api/sources/preview',json=request).json()
    assert preview['selected_sheet']==sheet and preview['saved_profile']
    assert preview['source_options']['number_format']=='comma_decimal'
    normalized=client.post('/api/sources/normalize',json=request)
    assert normalized.status_code==200,normalized.text
    # Wizard ingestion without a sheet argument must use the confirmed sheet.
    ingested=client.post('/api/kb/ingest',json=request)
    assert ingested.status_code==200,ingested.text
    canonical=store.add_dataframe.call_args.args[0]
    assert canonical.invoice_total.sum()==pytest.approx(1254.56)
    assert str(canonical.date.iloc[0].date())=='2026-05-04'
    # Dashboard and fine-tuned calculator consume the same approved source.
    from app.api.analytics import _load_canonical,KPIRequest
    dashboard,mapping=_load_canonical(KPIRequest(**request))
    assert dashboard.invoice_total.sum()==pytest.approx(1254.56)
    from app.analytics.capability_service import try_execute
    record=registry.get_file_by_path(path)
    plan=dict(metric='purchase_amount',operation='list',time='all',group=[],filters={},scope='own',needs=[])
    result=try_execute(plan,('generic_files',[record]),date(2026,5,6))
    assert result['status']=='answer',result
    assert len(result['result']['rows'])==2
    assert float(sum(row[-1] for row in result['result']['rows']))==pytest.approx(1254.56)
    assert result['provenance']['source_contract']['selected_sheet']==sheet

def test_quick_ingest_uses_reviewed_sheet_in_background(pipeline,monkeypatch):
    client,registry,store,files=pipeline
    path=client.post('/api/files/upload',files={'file':('quick.xlsx',workbook())}).json()['file_path']
    initial=client.post('/api/files/quick-ingest',json={'file_path':path,'domain':'pharmacy'})
    assert initial.status_code==200 and initial.json()['status']=='mapping_required'
    assert confirm(client,path).status_code==200
    # Run the production worker synchronously in the isolated test registry.
    class ImmediateThread:
        def __init__(self,target,args,**kw):self.target=target;self.args=args
        def start(self):self.target(*self.args)
    monkeypatch.setattr(files.threading,'Thread',ImmediateThread)
    response=client.post('/api/files/quick-ingest',json={'file_path':path,'domain':'pharmacy'})
    assert response.status_code==200,response.text
    assert registry.get_file_by_path(path).status=='active'
    assert store.add_dataframe.call_args.args[0].invoice_total.sum()==pytest.approx(1254.56)

def test_ambiguous_dates_do_not_save_a_bad_contract(pipeline):
    client,registry,store,files=pipeline
    path=client.post('/api/files/upload',files={'file':('ambiguous.xlsx',workbook())}).json()['file_path']
    rejected=confirm(client,path,source_options={'date_format':'auto','number_format':'comma_decimal'})
    assert rejected.status_code==400 and 'Ambiguous date' in rejected.text
    from app.schema.source_contract import get_contract
    assert get_contract(path,'pharmacy') is None
    store.add_dataframe.assert_not_called()
    assert confirm(client,path).status_code==200

def test_strict_formats_and_legacy_compatibility():
    from app.schema.normalize import parse_source_percent
    assert parse_source_percent('12,5% Off',{'number_format':'comma_decimal'})==12.5
    assert parse_source_number('1.234,56',{'number_format':'comma_decimal'})==1234.56
    assert parse_source_number('1,234.56',{'number_format':'dot_decimal'})==1234.56
    with pytest.raises(ValueError):parse_source_number('1.234,56',{'number_format':'dot_decimal'})
    with pytest.raises(ValueError):parse_source_date('04/05/2026',{'date_format':'auto'})
    assert parse_source_date('04/05/2026',{'date_format':'month_first'}).date()==date(2026,4,5)
    assert parse_source_date('04/05/2026',{'date_format':'day_first'}).date()==date(2026,5,4)
    assert parse_source_number('Rs 1,234.50',{})==1234.5
    assert parse_source_date(45000,{'date_format':'excel_serial'}).date()==date(2023,3,15)
    assert parse_source_date('2026-10-22T23:30:00Z',{'timezone':'Asia/Karachi'}).date()==date(2026,10,23)
    assert parse_source_date('2026-10-22T23:30:00Z',{'timezone':'UTC'}).date()==date(2026,10,22)


def test_bad_later_row_does_not_replace_a_confirmed_contract(pipeline):
    client,registry,store,files=pipeline
    path=client.post('/api/files/upload',files={'file':('later.xlsx',workbook())}).json()['file_path']
    assert confirm(client,path).status_code==200
    from app.schema.source_contract import get_contract
    before=get_contract(path,'pharmacy')
    # An incompatible replacement policy must not overwrite the working approval.
    rejected=confirm(client,path,source_options={'date_format':'day_first','number_format':'dot_decimal'})
    assert rejected.status_code==400
    assert get_contract(path,'pharmacy')==before


@pytest.mark.parametrize('extension',['csv','xlsx'])
def test_comma_decimal_thousands_are_not_preparsed_as_fractions(pipeline,extension):
    client,registry,store,files=pipeline
    data=pd.DataFrame({'Medicine':['Panadol','Brufen'],'Total':['1.234','2.000']})
    buffer=io.BytesIO()
    if extension=='xlsx':data.to_excel(buffer,index=False);content=buffer.getvalue()
    else:content=data.to_csv(index=False).encode()
    path=client.post('/api/files/upload',files={'file':('thousands.'+extension,content)}).json()['file_path']
    response=client.post('/api/sources/mapping/confirm',json=dict(file_path=path,domain='pharmacy',mapping={'Medicine':'product_id','Total':'amount'},source_options={'number_format':'comma_decimal','date_format':'auto'}))
    assert response.status_code==200,response.text
    assert sum(row['amount'] for row in response.json()['data_preview'])==3234
    # A later read must retain the same interpretation.
    normalized=client.post('/api/sources/normalize',json={'file_path':path,'domain':'pharmacy'})
    assert normalized.status_code==200,normalized.text
    from app.api.analytics import _load_canonical,KPIRequest
    result,_=_load_canonical(KPIRequest(file_path=path,domain='pharmacy'))
    assert result.amount.sum()==3234


def test_review_does_not_mark_an_existing_ingestion_pending(pipeline):
    client,registry,store,files=pipeline
    path=client.post('/api/files/upload',files={'file':('active.xlsx',workbook())}).json()['file_path']
    assert confirm(client,path).status_code==200
    assert client.post('/api/kb/ingest',json={'file_path':path,'domain':'pharmacy'}).status_code==200
    assert registry.get_file_by_path(path).status=='active'
    assert client.post('/api/sources/preview',json={'file_path':path,'domain':'pharmacy'}).status_code==200
    assert confirm(client,path).status_code==200
    assert client.post('/api/sources/normalize',json={'file_path':path,'domain':'pharmacy'}).status_code==200
    assert registry.get_file_by_path(path).status=='active'


def test_legacy_calculator_dates_still_require_format_instead_of_guessing(tmp_path):
    from app.analytics.capability_files import build_file_dataset,apply_file_kind,parse_file_dates
    path=tmp_path/'legacy.csv';path.write_text('legacy')
    frame=pd.DataFrame({'ID':['I1'],'Medicine':['Panadol'],'Date':['04/05/2026'],'Total':[10]})
    ds=build_file_dataset(frame,{'ID':'invoice_id','Medicine':'description','Date':'date','Total':'invoice_total'},SimpleNamespace(file_path=str(path),filename='legacy.csv'),'test')
    ds=apply_file_kind(ds,'sales')
    assert parse_file_dates(ds,{})['clarification']['slot']=='source_date_format'
