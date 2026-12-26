<?php
/**
 * Plugin Name: MCP-Hub für MailPoet
 * Description: Lässt den MCP-Hub MailPoet-Newsletter lesen, als Entwurf anlegen, für einen Termin einplanen und die Einplanung aufheben. Sofort versenden kann es nicht.
 * Version: 1.0.0
 * Requires at least: 6.5
 * Requires PHP: 7.4
 * Requires Plugins: mailpoet
 * Author: Holger Heidkamp
 * License: GPL-2.0-or-later
 *
 * MailPoet bietet Anlegen und Einplanen nur über admin-ajax an, und dort gelten Anwendungspasswörter nicht.
 * Diese Datei stellt dafür wenige REST-Routen unter /wp-json/mcp-hub/v1 bereit und ruft dahinter dieselben
 * MailPoet-Klassen auf wie die Oberfläche. Keine eigenen Tabellen, keine Einstellungen, keine offenen Routen:
 * Jede verlangt eine Anmeldung mit dem MailPoet-Recht "E-Mails verwalten".
 *
 * Sicherungen: nur Standard-Newsletter; ändern und einplanen nur im Entwurf; Termin mindestens fünf Minuten in
 * der Zukunft. MailPoets sending_queue.add versendet SOFORT, wenn keine Einplanung gespeichert ist. Darum wird
 * die gespeicherte Einplanung vor dem Aufruf aus der Datenbank zurückgelesen.
 */

namespace McpHub\MailPoet;

if (!defined('ABSPATH')) exit;

const VERSION = '1.0.0';
const NS = 'mcp-hub/v1';
const MIN_LEAD = 300;

class Fail extends \Exception {
  public $status;
  public function __construct(string $message, int $status = 400) {
    parent::__construct($message);
    $this->status = $status;
  }
}

add_action('rest_api_init', function () {
  $id = '/newsletters/(?P<id>\d+)';
  $routes = [
    ['GET', '/newsletters', 'list_all'],
    ['POST', '/newsletters', 'create'],
    ['GET', $id, 'read'],
    ['POST', $id, 'update'],
    ['DELETE', $id, 'trash'],
    ['POST', $id . '/schedule', 'schedule'],
    ['POST', $id . '/unschedule', 'unschedule'],
  ];
  foreach ($routes as [$method, $path, $fn]) {
    register_rest_route(NS, $path, [
      'methods' => $method,
      'permission_callback' => function () {
        return current_user_can('mailpoet_manage_emails');
      },
      'callback' => function (\WP_REST_Request $r) use ($fn) {
        try {
          if (!class_exists('\MailPoet\DI\ContainerWrapper')) throw new Fail('MailPoet ist nicht aktiv.', 503);
          return rest_ensure_response(call_user_func(__NAMESPACE__ . '\\' . $fn, $r));
        } catch (Fail $e) {
          return new \WP_Error('mcp_hub_mailpoet', $e->getMessage(), ['status' => $e->status]);
        } catch (\Throwable $e) {
          error_log('mcp-hub-mailpoet: ' . $e);
          return new \WP_Error('mcp_hub_mailpoet', 'MailPoet meldet einen Fehler (' . get_class($e) . '). Einzelheiten stehen im PHP-Log.', ['status' => 500]);
        }
      },
    ]);
  }
});

// ---- MailPoet aufrufen ----

function api(string $endpoint, string $method, array $data) {
  $ep = \MailPoet\DI\ContainerWrapper::getInstance()->get('MailPoet\\API\\JSON\\v1\\' . $endpoint);
  $res = $ep->$method($data);
  if ($res instanceof \MailPoet\API\JSON\ErrorResponse) {
    $msg = implode(' ', array_map(function ($e) { return $e['message']; }, $res->errors));
    throw new Fail('MailPoet: ' . ($msg ?: 'unbekannter Fehler'), $res->status >= 400 ? $res->status : 400);
  }
  return $res;
}

/** Ein Standard-Newsletter, wie MailPoet ihn liefert; alles andere (Willkommensmails, Automationen …) ist tabu. */
function load(int $id): array {
  // Doctrine merkt sich Objekte je Aufruf; für die Prüfungen zählt nur der Stand in der Datenbank.
  \MailPoet\DI\ContainerWrapper::getInstance()->get(\MailPoetVendor\Doctrine\ORM\EntityManager::class)->clear();
  $res = api('Newsletters', 'get', ['id' => $id]);
  $n = $res->data;
  if ($n['type'] !== 'standard') throw new Fail('Das ist kein Standard-Newsletter. Andere Mail-Arten fasst der Hub nicht an.', 409);
  if ($n['deleted_at']) throw new Fail('Der Newsletter liegt im Papierkorb.', 409);
  $n['preview_url'] = 'https:' . $res->meta['preview_url'];
  return $n;
}

function to_local(?string $utc): ?string {
  return $utc ? get_date_from_gmt($utc, 'Y-m-d\TH:i:s') : null;
}

function version(array $n): string {
  $lists = array_map(function ($s) { return (int)$s['id']; }, $n['segments'] ?? []);
  sort($lists);
  $post = $n['wp_post_id'] ? get_post_field('post_content', (int)$n['wp_post_id'], 'raw') : '';
  return md5((string)wp_json_encode([$n['subject'], $n['preheader'] ?? '', $n['body'] ?? null, $post, $lists,
    $n['sender_name'] ?? '', $n['sender_address'] ?? '', $n['reply_to_address'] ?? '']));
}

function row(array $n): array {
  $queue = is_array($n['queue'] ?? null) ? $n['queue'] : null;
  $at = $n['status'] === 'scheduled' ? ($queue['scheduled_at'] ?? null) : null;
  return [
    'id' => (int)$n['id'],
    'subject' => $n['subject'],
    'status' => $n['status'],
    'scheduled_at' => to_local($at),
    'sent_at' => to_local($n['sent_at']),
    'updated_at' => to_local($n['updated_at']),
    'lists' => array_map(function ($s) { return ['id' => (int)$s['id'], 'name' => $s['name']]; }, $n['segments'] ?? []),
    'editor' => $n['wp_post_id'] ? 'block' : 'classic',
  ];
}

function detail(array $n): array {
  return row($n) + [
    'preheader' => $n['preheader'],
    'sender_name' => $n['sender_name'],
    'sender_address' => $n['sender_address'],
    'reply_to_address' => $n['reply_to_address'],
    'body' => $n['body'],
    'post_content' => $n['wp_post_id'] ? get_post_field('post_content', (int)$n['wp_post_id'], 'raw') : null,
    'preview_url' => $n['preview_url'],
    'version' => version($n),
  ];
}

function lists(): array {
  $r = new \WP_REST_Request('GET', '/mailpoet/v1/segments');
  $r->set_query_params(['per_page' => 100]);
  $res = rest_do_request($r);
  if ($res->is_error()) return [];
  $out = [];
  foreach ($res->get_data()['data']['items'] as $s) {
    if ($s['deleted_at']) continue;
    $out[] = ['id' => (int)$s['id'], 'name' => $s['name'], 'type' => $s['type'], 'subscribed' => (int)($s['subscribers_count']['subscribed'] ?? 0)];
  }
  return $out;
}

// ---- Eingaben ----

function fields(\WP_REST_Request $r): array {
  $in = (array)$r->get_json_params();
  $data = [];
  foreach (['subject', 'preheader'] as $k) {
    if (!array_key_exists($k, $in)) continue;
    if (!is_string($in[$k])) throw new Fail("$k muss Text sein.");
    $data[$k] = trim(wp_strip_all_tags($in[$k]));
  }
  if (isset($data['subject']) && $data['subject'] === '') throw new Fail('Der Betreff fehlt.');
  if (array_key_exists('body', $in)) {
    if (!is_array($in['body']) || empty($in['body']['content']['blocks'])) throw new Fail('body braucht content.blocks.');
    $data['body'] = wp_json_encode($in['body']);
  }
  if (array_key_exists('list_ids', $in)) {
    $ids = array_values(array_unique(array_map('intval', (array)$in['list_ids'])));
    $unknown = array_diff($ids, array_column(lists(), 'id'));
    if (!$ids || $unknown) throw new Fail($ids ? 'Diese Listen gibt es nicht: ' . implode(', ', $unknown) : 'Mindestens eine Liste angeben.');
    $data['segments'] = array_map(function ($i) { return ['id' => (string)$i]; }, $ids);
  }
  return $data;
}

function need_draft(array $n, string $what): void {
  if ($n['status'] !== 'draft' || !empty($n['queue'])) {
    throw new Fail("$what geht nur bei Entwürfen; dieser Newsletter hat den Status '{$n['status']}'."
      . ($n['status'] === 'scheduled' ? ' Bitte zuerst die Einplanung aufheben.' : ''), 409);
  }
}

// ---- Routen ----

function list_all(\WP_REST_Request $r): array {
  $q = new \WP_REST_Request('GET', '/mailpoet/v1/newsletters');
  $q->set_query_params(['type' => 'standard', 'per_page' => min(100, max(1, (int)($r['limit'] ?: 30))),
    'sort_by' => 'id', 'sort_order' => 'desc', 'group' => (string)($r['status'] ?: 'all')]);
  $res = rest_do_request($q);
  if ($res->is_error()) throw new Fail('MailPoet: ' . $res->as_error()->get_error_message(), $res->get_status());
  $d = $res->get_data()['data'];
  return ['newsletters' => array_map(__NAMESPACE__ . '\\row', $d['items']), 'total' => (int)$d['meta']['count'],
    'lists' => lists(), 'timezone' => wp_timezone_string(), 'now' => current_time('Y-m-d\TH:i:s'),
    'mailpoet' => defined('MAILPOET_VERSION') ? MAILPOET_VERSION : null, 'plugin' => VERSION];
}

function read(\WP_REST_Request $r): array {
  return detail(load((int)$r['id']));
}

function create(\WP_REST_Request $r): array {
  $data = fields($r);
  if (empty($data['subject']) || empty($data['body'])) throw new Fail('Betreff und Inhalt werden gebraucht.');
  $res = api('Newsletters', 'save', $data + ['type' => 'standard']);
  return detail(load((int)$res->data['id']));
}

function update(\WP_REST_Request $r): array {
  $n = load((int)$r['id']);
  need_draft($n, 'Ändern');
  $data = fields($r);
  if (isset($data['body']) && $n['wp_post_id']) {
    throw new Fail('Dieser Newsletter stammt aus dem Block-Editor. Den Inhalt bitte in MailPoet ändern; Betreff, Vorschautext und Listen gehen auch hier.', 409);
  }
  if (!$data) throw new Fail('Nichts zu ändern.');
  api('Newsletters', 'save', $data + ['id' => $n['id']]);
  return detail(load((int)$n['id']));
}

function trash(\WP_REST_Request $r): array {
  $n = load((int)$r['id']);
  need_draft($n, 'In den Papierkorb legen');
  api('Newsletters', 'trash', ['id' => $n['id']]);
  return ['id' => (int)$n['id'], 'status' => 'trash'];
}

function schedule(\WP_REST_Request $r): array {
  $n = load((int)$r['id']);
  $id = (int)$n['id'];
  need_draft($n, 'Einplanen');
  $in = (array)$r->get_json_params();
  $at = \DateTimeImmutable::createFromFormat('!Y-m-d\TH:i', (string)($in['at'] ?? ''), wp_timezone());
  // Der Rückvergleich fängt den 31. Februar und die ausfallende Stunde der Zeitumstellung ab.
  if (!$at || $at->format('Y-m-d\TH:i') !== $in['at']) throw new Fail('at muss ein gültiger Zeitpunkt JJJJ-MM-TTTHH:MM sein (Ortszeit des Blogs).');
  if ($at->getTimestamp() < time() + MIN_LEAD) throw new Fail('Der Termin muss mindestens fünf Minuten in der Zukunft liegen.');
  if (empty($in['version']) || !hash_equals(version($n), (string)$in['version'])) {
    throw new Fail('Der Newsletter wurde seit der Vorschau geändert. Bitte neu ansehen und erneut einplanen.', 409);
  }
  if (empty($n['segments'])) throw new Fail('Der Newsletter hat noch keine Liste.');
  $content = $n['wp_post_id'] ? get_post_field('post_content', (int)$n['wp_post_id'], 'raw') : wp_json_encode($n['body'] ?? '');
  if (!$n['wp_post_id'] && strpos((string)$content, '[link:subscription_unsubscribe') === false) {
    throw new Fail('Im Newsletter fehlt der Abmeldelink ([link:subscription_unsubscribe_url]).');
  }

  $utc = $at->setTimezone(new \DateTimeZone('UTC'))->format('Y-m-d H:i:s');
  try {
    api('Newsletters', 'save', ['id' => $id, 'options' => ['isScheduled' => '1', 'scheduledAt' => $utc, 'scheduleMode' => 'website_time']]);
    $o = load($id)['options'];
    if (($o['isScheduled'] ?? '') !== '1' || ($o['scheduledAt'] ?? '') !== $utc || ($o['scheduleMode'] ?? 'website_time') === 'subscriber_timezone') {
      throw new Fail('MailPoet hat den Termin nicht gespeichert. Es wurde nichts eingeplant und nichts versendet.', 500);
    }
    api('SendingQueue', 'add', ['newsletter_id' => $id]);
  } catch (\Throwable $e) {
    // Kein halber Zustand: ohne Einplanung zurück zum Entwurf.
    try {
      api('Newsletters', 'save', ['id' => $id, 'options' => ['isScheduled' => '0', 'scheduledAt' => '']]);
    } catch (\Throwable $e2) {
      error_log('mcp-hub-mailpoet: ' . $e2);
    }
    throw $e;
  }
  $after = load($id);
  if ($after['status'] !== 'scheduled' || ($after['queue']['scheduled_at'] ?? '') !== $utc) {
    throw new Fail("Unerwarteter Zustand nach dem Einplanen: Status '{$after['status']}'. Bitte sofort in MailPoet nachsehen.", 500);
  }
  return row($after);
}

function unschedule(\WP_REST_Request $r): array {
  $n = load((int)$r['id']);
  if ($n['status'] !== 'scheduled') throw new Fail("Der Newsletter ist nicht eingeplant (Status '{$n['status']}').", 409);
  api('Newsletters', 'save', ['id' => $n['id'], 'options' => ['isScheduled' => '0', 'scheduledAt' => '']]);
  $after = load((int)$n['id']);
  if ($after['status'] !== 'draft' || !empty($after['queue'])) throw new Fail('MailPoet hat die Einplanung nicht aufgehoben. Bitte in MailPoet nachsehen.', 500);
  return row($after);
}
