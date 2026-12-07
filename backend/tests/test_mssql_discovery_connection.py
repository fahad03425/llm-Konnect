import sys
from types import SimpleNamespace

from sqlalchemy.dialects.mssql.pyodbc import MSDialect_pyodbc
from sqlalchemy.engine import make_url

from app.connectors import local_discovery, sql


def _odbc_options(connection_string):
    connector = sql.SQLConnector(connection_string, "mssql")
    args, _ = MSDialect_pyodbc().create_connect_args(make_url(connector.connection_string))
    return dict(option.split("=", 1) for option in args[0].lower().split(";"))


def test_discovered_sql_server_url_reconnects_to_named_instance(monkeypatch):
    server = r".\SQLEXPRESS"
    cursor = SimpleNamespace(execute=lambda _: None, fetchall=lambda: [("Pharmacy POS+",)])
    connection = SimpleNamespace(cursor=lambda: cursor, close=lambda: None)
    monkeypatch.setitem(sys.modules, "pyodbc", SimpleNamespace(
        drivers=lambda: ["ODBC Driver 18 for SQL Server"],
        connect=lambda *args, **kwargs: connection,
    ))
    monkeypatch.setattr(sql, "get_local_mssql_instances", lambda: [server])

    [database] = local_discovery._discover_mssql_databases()
    options = _odbc_options(database["connection_string"])
    assert options["server"] == server.lower()
    assert options["database"] == "pharmacy pos+"
    assert options["trusted_connection"] == "yes"


def test_previously_discovered_sql_server_url_decodes_instance_separator():
    options = _odbc_options(
        "mssql+pyodbc://@.%5CSQLEXPRESS/PharmacyPOS"
        "?driver=ODBC+Driver+18+for+SQL+Server&trusted_connection=yes&TrustServerCertificate=yes"
    )
    assert options["server"] == r".\sqlexpress"
    assert options["database"] == "pharmacypos"
