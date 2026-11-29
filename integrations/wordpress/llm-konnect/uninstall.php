<?php
/**
 * LLM-Konnect WordPress plugin uninstall handler.
 *
 * Removes all plugin options from the database when the plugin is deleted
 * through the WordPress admin UI.
 */

if (!defined('WP_UNINSTALL_PLUGIN')) {
    exit;
}

delete_option('llm_konnect_wordpress');
