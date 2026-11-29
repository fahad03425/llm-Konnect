LLM-Konnect Knowledge Base for WordPress
======================================

Zip the llm-konnect directory, upload it in Plugins > Add New > Upload Plugin,
and activate it. Open Tools > LLM-Konnect as an administrator. The WordPress
server and the backend must run on the same machine and network namespace.

## Setup

1. Verify the backend port (default 8760) and choose its business domain.
2. Click "Verify and save" to confirm the backend is reachable.

## Post/page indexing

Enter a published public post or page ID to index its permalink. Initial
indexing and refresh require an accessible public page and an online backend.
Private/password-protected posts, loopback URLs and previews are not imported.

## WooCommerce data sync

When WooCommerce is active, the plugin shows "Sync orders" and "Sync products"
buttons. Each exports up to 500 recent records as CSV and sends them to the
backend's /api/kb/ingest endpoint for local analytics and AI-powered questions.

## Ask

After indexing, select the saved source and ask a question. Previously indexed
content is answered from local storage in strict offline mode. References show
the public source link and paragraph label when provided.

## Uninstall

Deactivating the plugin preserves settings for reactivation. Deleting the
plugin through the WordPress admin removes all stored options. It does not
remove backend data.

## Notes

- The plugin does not start a backend or modify any network setting.
- Changing the connection clears only the plugin source list.
- Requires PHP 8.0+.
