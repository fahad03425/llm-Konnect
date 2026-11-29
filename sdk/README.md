# LLM-Konnect Python SDK

Build the wheel from the project root with an installed build backend.
Install the resulting wheel locally and point the client at a running
LLM-Konnect loopback backend. The client has no external dependencies.

    python -m build --wheel --no-isolation
    python -m pip install --no-deps dist/llm_konnect-0.1.0-py3-none-any.whl

    from llm_konnect import KonnectClient

    client = KonnectClient("http://127.0.0.1:8760", domain="ecommerce")
    print(client.health())
    result = client.ingest(r"C:/data/returns.txt")
    reply = client.ask("When can orders be returned?", session_id="returns",
                       file_ids=[result["file_id"]])
    print(reply["answer"], reply["sources"])

The file path must be accessible to the backend. The SDK also exposes
website indexing, KPIs and report generation through the backend API.
Use a strict-offline backend for offline workflows. New remote website
fetches are unavailable under strict offline policy. API errors raise
KonnectError with an HTTP status when available.
