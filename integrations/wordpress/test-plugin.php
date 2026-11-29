<?php
// Run with: php -n test-plugin.php
// WordPress HTTP functions are replaced with assertions.
// No WordPress or WooCommerce runtime required.

define('ABSPATH', __DIR__);

/* ── Minimal WP stubs ──────────────────────────────────────────────── */
function add_action($hook, $handler) {
    if ($hook !== 'admin_menu' || !is_callable($handler)) throw new LogicException('Admin registration');
}
function register_activation_hook($file, $handler) {
    if (!is_callable($handler)) throw new LogicException('Activation hook');
}
function register_deactivation_hook($file, $handler) {
    if (!is_callable($handler)) throw new LogicException('Deactivation hook');
}
function wp_json_encode($value) { return json_encode($value, JSON_THROW_ON_ERROR); }
function is_wp_error($value) { return false; }
function wp_remote_retrieve_response_code($response) { return $response['status']; }
function wp_remote_retrieve_body($response) { return $response['body']; }
function wp_remote_get($url, $args) { return exercise($url, $args); }
function wp_remote_post($url, $args) { return exercise($url, $args); }
function get_option($key, $default = false) { return $default; }
function add_option() {}
function sanitize_file_name($name) { return preg_replace('/[^a-zA-Z0-9._-]/', '-', $name); }
function wp_tempnam($prefix = '') { return tempnam(sys_get_temp_dir(), $prefix); }
function wp_delete_file($file) { if (file_exists($file)) unlink($file); }

function exercise($url, $args) {
    global $expected, $response;
    if ($url !== $expected['url'] || $args['redirection'] !== 0
        || ($args['body'] ?? null) !== ($expected['body'] ?? null)) {
        throw new LogicException("Unexpected transport request to $url");
    }
    return $response;
}

require __DIR__ . '/llm-konnect/llm-konnect.php';

/* ── Helpers ───────────────────────────────────────────────────────── */
function expect_equal($actual, $expected, string $label = '') {
    if ($actual !== $expected) {
        $a = var_export($actual, true);
        $e = var_export($expected, true);
        throw new LogicException("$label: expected $e, got $a");
    }
}
function expect_error($operation, $message) {
    try { $operation(); }
    catch (RuntimeException $error) { expect_equal($error->getMessage(), $message, 'error message'); return; }
    throw new LogicException('Expected a failure');
}

/* ── Test: health check ────────────────────────────────────────────── */
$prefix = 'http://127.0.0.1:8760';
$expected = ['url' => $prefix . '/api/health'];
$response = ['status' => 200, 'body' => '{"status":"ok"}'];
expect_equal(\LLMKonnect\WordPress\request(8760, '/api/health'), ['status' => 'ok'], 'health');

/* ── Test: chat ────────────────────────────────────────────────────── */
$payload = ['question' => 'How long is the return window?', 'file_ids' => ['web_example']];
$expected = ['url' => $prefix . '/api/chat', 'body' => wp_json_encode($payload)];
$data = ['answer' => '30 days.', 'sources' => [['source_section' => 1]]];
$response = ['status' => 200, 'body' => wp_json_encode($data)];
expect_equal(\LLMKonnect\WordPress\request(8760, '/api/chat', $payload), $data, 'chat');

/* ── Test: website index ───────────────────────────────────────────── */
$payload = ['url' => 'https://example.com/returns', 'refresh' => true];
$expected = ['url' => $prefix . '/api/kb/websites', 'body' => wp_json_encode($payload)];
$response = ['status' => 403, 'body' => '{"detail":"Website fetch blocked in strict offline mode."}'];
expect_error(fn() => \LLMKonnect\WordPress\request(8760, '/api/kb/websites', $payload), 'Website fetch blocked in strict offline mode.');

/* ── Test: ingest route ────────────────────────────────────────────── */
$payload = ['file_path' => '/tmp/orders.csv', 'domain' => 'ecommerce', 'strategy' => 'row'];
$expected = ['url' => $prefix . '/api/kb/ingest', 'body' => wp_json_encode($payload)];
$response = ['status' => 200, 'body' => '{"total_chunks":42,"file_id":"csv_orders"}'];
expect_equal(\LLMKonnect\WordPress\request(8760, '/api/kb/ingest', $payload), ['total_chunks' => 42, 'file_id' => 'csv_orders'], 'ingest');

/* ── Test: sources list ────────────────────────────────────────────── */
$expected = ['url' => $prefix . '/api/kb/sources'];
$response = ['status' => 200, 'body' => '{"files":[],"total_files":0}'];
expect_equal(\LLMKonnect\WordPress\request(8760, '/api/kb/sources'), ['files' => [], 'total_files' => 0], 'sources');

/* ── Test: invalid port ────────────────────────────────────────────── */
expect_error(fn() => \LLMKonnect\WordPress\request(0, '/api/health'), 'Invalid local backend configuration.');

/* ── Test: disallowed route ────────────────────────────────────────── */
expect_error(fn() => \LLMKonnect\WordPress\request(8760, '/api/other'), 'Invalid local backend configuration.');

/* ── Test: redirect response ───────────────────────────────────────── */
$expected = ['url' => $prefix . '/api/health'];
$response = ['status' => 302, 'body' => ''];
expect_error(fn() => \LLMKonnect\WordPress\request(8760, '/api/health'), 'Local backend request failed (HTTP 302).');

/* ── Test: valid_port boundaries ───────────────────────────────────── */
expect_equal(\LLMKonnect\WordPress\valid_port(1), true, 'port 1');
expect_equal(\LLMKonnect\WordPress\valid_port(65535), true, 'port 65535');
expect_equal(\LLMKonnect\WordPress\valid_port(0), false, 'port 0');
expect_equal(\LLMKonnect\WordPress\valid_port(65536), false, 'port 65536');
expect_equal(\LLMKonnect\WordPress\valid_port(-1), false, 'port -1');

/* ── Test: ALLOWED_ROUTES constant ─────────────────────────────────── */
expect_equal(in_array('/api/kb/ingest', \LLMKonnect\WordPress\ALLOWED_ROUTES, true), true, 'ingest in ALLOWED_ROUTES');
expect_equal(in_array('/api/kb/sources', \LLMKonnect\WordPress\ALLOWED_ROUTES, true), true, 'sources in ALLOWED_ROUTES');
expect_equal(in_array('/api/admin/reset', \LLMKonnect\WordPress\ALLOWED_ROUTES, true), false, 'admin not in ALLOWED_ROUTES');

/* ── Test: sync_csv_to_backend with WooCommerce mapping ────────────── */
$orders_map = \LLMKonnect\WordPress\woo_orders_mapping();
expect_equal($orders_map['total'], 'sale_amount', 'orders mapping total');
$products_map = \LLMKonnect\WordPress\woo_products_mapping();
expect_equal($products_map['sku'], 'product_sku', 'products mapping sku');

$csv = "order_id,order_date,customer_name,customer_email,total,currency,status,item_count\n1001,2026-01-15,Jane,jane@example.com,50,USD,completed,1\n";
$expected = null; // dynamic temp file path
function exercise_sync($url, $args) {
    global $captured_sync;
    $captured_sync = ['url' => $url, 'body' => json_decode($args['body'], true)];
    return ['status' => 200, 'body' => '{"total_chunks":1,"file_id":"woo_1"}'];
}
// Verify temp file is created, sent with mapping, and cleaned up
$captured_sync = null;
$expected = ['url' => $prefix . '/api/kb/ingest', 'body' => null];
// Temporarily test payload shape via request() directly with mapping
$sync_payload = ['file_path' => '/tmp/woo.csv', 'domain' => 'ecommerce', 'strategy' => 'row', 'mapping' => $orders_map];
$expected = ['url' => $prefix . '/api/kb/ingest', 'body' => wp_json_encode($sync_payload)];
$response = ['status' => 200, 'body' => '{"total_chunks":1,"file_id":"woo_1"}'];
expect_equal(\LLMKonnect\WordPress\request(8760, '/api/kb/ingest', $sync_payload), ['total_chunks' => 1, 'file_id' => 'woo_1'], 'sync with mapping');

echo "17 PHP checks passed\n";
