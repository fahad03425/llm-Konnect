<?php
/**
 * Plugin Name: LLM-Konnect Knowledge Base
 * Plugin URI:  https://github.com/fahad03425/llm-Konnect
 * Description: Index public WordPress posts, sync WooCommerce orders and products, and ask grounded questions using a local LLM-Konnect backend.
 * Version: 0.2.0
 * Requires PHP: 8.0
 * Author: LLM-Konnect
 * License: MIT
 */

namespace LLMKonnect\WordPress;

if (!defined('ABSPATH')) {
    exit;
}

const OPTION = 'llm_konnect_wordpress';
const ALLOWED_ROUTES = ['/api/health', '/api/kb/websites', '/api/chat', '/api/kb/ingest', '/api/kb/sources'];

/* ── Lifecycle hooks ───────────────────────────────────────────────── */

function activate(): void {
    $existing = get_option(OPTION);
    if ($existing === false) {
        add_option(OPTION, ['port' => 8760, 'domain' => 'ecommerce', 'sources' => []], '', false);
    }
}

function deactivate(): void {
    // Settings are preserved on deactivate so the user can reactivate without losing config.
    // Full cleanup happens only on uninstall (see uninstall.php).
}

register_activation_hook(__FILE__, __NAMESPACE__ . '\activate');
register_deactivation_hook(__FILE__, __NAMESPACE__ . '\deactivate');

/* ── HTTP transport ────────────────────────────────────────────────── */

function valid_port(int $port): bool {
    return $port >= 1 && $port <= 65535;
}

function request(int $port, string $route, ?array $payload = null): array {
    if (!valid_port($port) || !in_array($route, ALLOWED_ROUTES, true)) {
        throw new \RuntimeException('Invalid local backend configuration.');
    }
    $args = ['timeout' => 120, 'redirection' => 0];
    if ($payload !== null) {
        $args['headers'] = ['Content-Type' => 'application/json'];
        $args['body'] = wp_json_encode($payload);
    }
    $url = 'http://127.0.0.1:' . $port . $route;
    $response = $payload === null ? wp_remote_get($url, $args) : wp_remote_post($url, $args);
    if (is_wp_error($response)) {
        throw new \RuntimeException('Cannot reach the local LLM-Konnect backend.');
    }
    $status = wp_remote_retrieve_response_code($response);
    $result = json_decode(wp_remote_retrieve_body($response), true);
    if ($status < 200 || $status >= 300 || !is_array($result)) {
        $detail = is_array($result) ? ($result['detail'] ?? null) : null;
        throw new \RuntimeException(is_string($detail) ? $detail : 'Local backend request failed (HTTP ' . $status . ').');
    }
    return $result;
}

/* ── WooCommerce data export ───────────────────────────────────────── */

/**
 * Export WooCommerce orders as a CSV string for backend ingestion.
 * Returns null when WooCommerce is not active or no orders exist.
 */
function export_woo_orders(int $limit = 500): ?string {
    if (!function_exists('wc_get_orders')) {
        return null;
    }
    $orders = wc_get_orders(['limit' => $limit, 'status' => ['completed', 'processing', 'on-hold'], 'orderby' => 'date', 'order' => 'DESC']);
    if (empty($orders)) {
        return null;
    }
    $lines = ["order_id,order_date,customer_name,customer_email,total,currency,status,item_count"];
    foreach ($orders as $order) {
        $lines[] = implode(',', [
            $order->get_id(),
            $order->get_date_created() ? $order->get_date_created()->date('Y-m-d') : '',
            '"' . str_replace('"', '""', $order->get_billing_first_name() . ' ' . $order->get_billing_last_name()) . '"',
            '"' . str_replace('"', '""', $order->get_billing_email()) . '"',
            $order->get_total(),
            $order->get_currency(),
            $order->get_status(),
            $order->get_item_count(),
        ]);
    }
    return implode("\n", $lines);
}

/**
 * Export WooCommerce products as a CSV string for backend ingestion.
 */
function export_woo_products(int $limit = 500): ?string {
    if (!function_exists('wc_get_products')) {
        return null;
    }
    $products = wc_get_products(['limit' => $limit, 'status' => 'publish', 'orderby' => 'date', 'order' => 'DESC']);
    if (empty($products)) {
        return null;
    }
    $lines = ["product_id,product_name,sku,price,regular_price,sale_price,stock_quantity,stock_status,category"];
    foreach ($products as $product) {
        $cats = wp_get_post_terms($product->get_id(), 'product_cat', ['fields' => 'names']);
        $lines[] = implode(',', [
            $product->get_id(),
            '"' . str_replace('"', '""', $product->get_name()) . '"',
            '"' . str_replace('"', '""', $product->get_sku()) . '"',
            $product->get_price(),
            $product->get_regular_price(),
            $product->get_sale_price(),
            $product->get_stock_quantity() ?? '',
            $product->get_stock_status(),
            '"' . str_replace('"', '""', is_array($cats) ? implode('; ', $cats) : '') . '"',
        ]);
    }
    return implode("\n", $lines);
}

/**
 * Canonical field mappings for WooCommerce CSV exports.
 */
function woo_orders_mapping(): array {
    return [
        'order_id'       => 'order_id',
        'order_date'     => 'order_date',
        'customer_name'  => 'customer_name',
        'customer_email' => 'customer_email',
        'total'          => 'sale_amount',
        'currency'       => 'currency',
        'status'         => 'fulfillment_status',
        'item_count'     => 'quantity',
    ];
}

function woo_products_mapping(): array {
    return [
        'product_id'     => 'platform_product_id',
        'product_name'   => 'product_name',
        'sku'            => 'product_sku',
        'price'          => 'unit_price',
        'regular_price'  => 'compare_at_price',
        'stock_quantity' => 'stock_qty',
        'category'       => 'category',
    ];
}

/**
 * Write CSV content to a temp file and POST it to /api/kb/ingest.
 */
function sync_csv_to_backend(int $port, string $domain, string $csv, string $label, array $mapping = []): array {
    $tmp = wp_tempnam('llmk_' . sanitize_file_name($label));
    if (!$tmp) {
        throw new \RuntimeException('Could not create a temporary file.');
    }
    // phpcs:ignore WordPress.WP.AlternativeFunctions.file_system_operations_file_put_contents
    file_put_contents($tmp, $csv);
    try {
        $payload = [
            'file_path' => $tmp,
            'domain'    => $domain,
            'strategy'  => 'row',
        ];
        if ($mapping) {
            $payload['mapping'] = $mapping;
        }
        return request($port, '/api/kb/ingest', $payload);
    } finally {
        wp_delete_file($tmp);
    }
}

/* ── Admin page ────────────────────────────────────────────────────── */

function page(): void {
    if (!current_user_can('manage_options')) {
        wp_die('Administrator access required.');
    }
    $settings = get_option(OPTION, ['port' => 8760, 'domain' => 'ecommerce', 'sources' => []]);
    $message = '';
    $is_error = false;
    $answer = null;
    $selected = 0;
    $woo_active = class_exists('WooCommerce');

    if (isset($_POST['konnect_action'])) {
        check_admin_referer('llm_konnect_wordpress');
        $action = sanitize_key(wp_unslash($_POST['konnect_action']));
        $selected = absint($_POST['post_id'] ?? 0);
        try {
            if ($action === 'connect') {
                $port = absint($_POST['port'] ?? 0);
                $domain = sanitize_key(wp_unslash($_POST['domain'] ?? ''));
                if (!in_array($domain, ['ecommerce', 'pharmacy'], true)) {
                    throw new \RuntimeException('Select a supported business domain.');
                }
                request($port, '/api/health');
                if ($port !== $settings['port'] || $domain !== $settings['domain']) {
                    $settings['sources'] = [];
                }
                $settings['port'] = $port;
                $settings['domain'] = $domain;
                update_option(OPTION, $settings, false);
                $message = 'Local backend connection verified.';
            } elseif ($action === 'index') {
                $post = get_post($selected);
                if (!$post || $post->post_status !== 'publish' || $post->post_password !== ''
                    || !in_array($post->post_type, ['post', 'page'], true)
                    || !is_post_publicly_viewable($post)) {
                    throw new \RuntimeException('Select a public, published post or page without a password.');
                }
                $url = get_permalink($post);
                if (!$url || !in_array(wp_parse_url($url, PHP_URL_SCHEME), ['http', 'https'], true)) {
                    throw new \RuntimeException('The post needs a public HTTP or HTTPS permalink.');
                }
                $result = request($settings['port'], '/api/kb/websites', [
                    'url' => $url, 'domain' => $settings['domain'], 'refresh' => !empty($_POST['refresh']),
                ]);
                if (empty($result['file_id']) || !is_string($result['file_id'])) {
                    throw new \RuntimeException('The backend returned no indexed source ID.');
                }
                $settings['sources'][$selected] = [
                    'file_id' => $result['file_id'], 'title' => get_the_title($post),
                ];
                update_option(OPTION, $settings, false);
                $message = 'The source is indexed and available in Ask.';
            } elseif ($action === 'ask') {
                $source = $settings['sources'][$selected] ?? null;
                $question = trim(sanitize_textarea_field(wp_unslash($_POST['question'] ?? '')));
                if (!$source || $question === '' || strlen($question) > 2000) {
                    throw new \RuntimeException('Select an indexed source and enter a question of up to 2000 bytes.');
                }
                $answer = request($settings['port'], '/api/chat', [
                    'question' => $question, 'domain' => $settings['domain'],
                    'session_id' => wp_generate_uuid4(), 'file_ids' => [$source['file_id']],
                ]);
            } elseif ($action === 'sync_orders' && $woo_active) {
                $csv = export_woo_orders();
                if ($csv === null) {
                    throw new \RuntimeException('No WooCommerce orders found.');
                }
                $result = sync_csv_to_backend($settings['port'], $settings['domain'], $csv, 'woo-orders', woo_orders_mapping());
                $message = 'Orders synced: ' . ($result['total_chunks'] ?? 0) . ' chunks indexed.';
            } elseif ($action === 'sync_products' && $woo_active) {
                $csv = export_woo_products();
                if ($csv === null) {
                    throw new \RuntimeException('No WooCommerce products found.');
                }
                $result = sync_csv_to_backend($settings['port'], $settings['domain'], $csv, 'woo-products', woo_products_mapping());
                $message = 'Products synced: ' . ($result['total_chunks'] ?? 0) . ' chunks indexed.';
            }
        } catch (\RuntimeException $error) {
            $message = $error->getMessage();
            $is_error = true;
        }
    }

    echo '<div class="wrap"><h1>LLM-Konnect</h1>';
    if ($message !== '') {
        echo '<div class="notice notice-' . ($is_error ? 'error' : 'success') . ' is-dismissible"><p>' . esc_html($message) . '</p></div>';
    }

    // ── Connection settings
    echo '<h2>Local backend</h2><form method="post">';
    wp_nonce_field('llm_konnect_wordpress');
    echo '<table class="form-table"><tr><th><label for="konnect-port">Port</label></th>';
    echo '<td><input id="konnect-port" type="number" name="port" min="1" max="65535" required value="' . esc_attr($settings['port']) . '" class="small-text"></td></tr>';
    echo '<tr><th><label for="konnect-domain">Domain</label></th><td><select id="konnect-domain" name="domain">';
    foreach (['ecommerce' => 'E-commerce', 'pharmacy' => 'Pharmacy'] as $value => $label) {
        echo '<option value="' . esc_attr($value) . '"' . selected($settings['domain'], $value, false) . '>' . esc_html($label) . '</option>';
    }
    echo '</select></td></tr></table>';
    echo '<p class="submit"><button class="button button-primary" name="konnect_action" value="connect">Verify and save</button></p></form>';

    // ── Index a post/page
    echo '<h2>Index a public post or page</h2><form method="post">';
    wp_nonce_field('llm_konnect_wordpress');
    echo '<table class="form-table"><tr><th><label for="konnect-post">Post ID</label></th>';
    echo '<td><input id="konnect-post" type="number" name="post_id" min="1" required value="' . esc_attr($selected ?: '') . '" class="small-text"></td></tr>';
    echo '<tr><th>Options</th><td><label><input type="checkbox" name="refresh" value="1"> Refresh existing source</label></td></tr></table>';
    echo '<p class="submit"><button class="button" name="konnect_action" value="index">Index source</button></p></form>';

    // ── WooCommerce sync
    if ($woo_active) {
        echo '<h2>WooCommerce data sync</h2>';
        echo '<p>Export WooCommerce orders and products to the local LLM-Konnect backend for analytics and AI-powered questions.</p>';
        echo '<form method="post" style="display:inline">';
        wp_nonce_field('llm_konnect_wordpress');
        echo '<button class="button" name="konnect_action" value="sync_orders">Sync orders</button></form> ';
        echo '<form method="post" style="display:inline">';
        wp_nonce_field('llm_konnect_wordpress');
        echo '<button class="button" name="konnect_action" value="sync_products">Sync products</button></form>';
    }

    // ── Ask
    if ($settings['sources']) {
        echo '<h2>Ask an indexed source</h2><form method="post">';
        wp_nonce_field('llm_konnect_wordpress');
        echo '<table class="form-table"><tr><th><label for="konnect-source">Source</label></th><td><select id="konnect-source" name="post_id">';
        foreach ($settings['sources'] as $id => $source) {
            echo '<option value="' . esc_attr($id) . '"' . selected($selected, $id, false) . '>' . esc_html($source['title']) . '</option>';
        }
        echo '</select></td></tr>';
        echo '<tr><th><label for="konnect-question">Question</label></th>';
        echo '<td><textarea id="konnect-question" name="question" required maxlength="2000" rows="3" class="large-text"></textarea></td></tr></table>';
        echo '<p class="submit"><button class="button button-primary" name="konnect_action" value="ask">Ask</button></p></form>';
    }

    // ── Answer display
    if (isset($answer['answer']) && is_string($answer['answer'])) {
        echo '<h2>Answer</h2><div class="card"><p>' . nl2br(esc_html($answer['answer'])) . '</p>';
        $references = $answer['sources'] ?? [];
        if (is_array($references) && $references) {
            echo '<h4>References</h4><ul>';
            foreach ($references as $reference) {
                $label = (string) ($reference['label'] ?? $reference['source_file'] ?? '');
                $link = esc_url($reference['source_url'] ?? '', ['http', 'https']);
                echo '<li>' . ($link ? '<a rel="noreferrer" href="' . $link . '">' . esc_html($label) . '</a>' : esc_html($label)) . '</li>';
            }
            echo '</ul>';
        }
        echo '</div>';
    }
    echo '</div>';
}

/* ── Menu registration ─────────────────────────────────────────────── */

add_action('admin_menu', static function (): void {
    add_management_page('LLM-Konnect', 'LLM-Konnect', 'manage_options', 'llm-konnect', __NAMESPACE__ . '\page');
});
