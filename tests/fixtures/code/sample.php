<?php
/**
 * Theme setup.
 */

add_action('wp_enqueue_scripts', 'belay_enqueue');
add_action('init', 'belay_menu');

function belay_enqueue() {
    wp_enqueue_style('belay', get_stylesheet_uri());
    wp_enqueue_script('belay', get_template_directory_uri() . '/js/app.js', [], null, true);
}

function belay_menu() {
    register_nav_menus(['primary' => __('Primary', 'belay')]);
}

class Belay_Walker extends Walker_Nav_Menu {
    public function start_el(&$output, $item, $depth = 0, $args = null, $id = 0) {
        $output .= '<li>' . esc_html($item->title);
    }
}
