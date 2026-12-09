<?php
// Prüft das Plugin mit dem echten Dispatcher und Signal von osTicket 1.17.7; alles andere ist nachgestellt.
error_reporting(E_ALL);
set_error_handler(function ($no, $str, $file, $line) { if ($no == E_DEPRECATED && strpos($file, '/inc/') !== false) return true; throw new ErrorException("$str ($file:$line)", 0, $no, $file, $line); });
define('INCLUDE_DIR', __DIR__ . '/inc/');
define('THIS_VERSION', 'v1.17.7');
function __($s) { return $s; }
function _S($s) { return $s; }

class Done extends Exception { public $status, $body; function __construct($c, $b) { parent::__construct("done"); $this->status = $c; $this->body = $b; } }
class Http { static function response($code, $content = false, $type = 'text/html', $cs = 'UTF-8') { throw new Done($code, $content); } }
class Osticket { static function get_path_info() { return $GLOBALS['PATH']; } }
class Config { }
abstract class PluginConfig extends Config { public $v = array(); function get($k, $d = null) { return isset($this->v[$k]) ? $this->v[$k] : $d; } }
class Plugin { public $cfg; function getConfig() { return $this->cfg; } }
class FormField { public $o; function __construct($o = array()) { $this->o = $o; } }
class SectionBreakField extends FormField {} class TextboxField extends FormField {} class BooleanField extends FormField {}
abstract class Controller { function access() { return true; } }
class ApiController extends Controller {
    function __construct($sapi = null) {}
    function requireApiKey() { if (empty($_SERVER['HTTP_X_API_KEY'])) Http::response(401, 'Valid API key required'); return true; }
}
class Misc { static function db2gmtime($v) { return strtotime($v . ' UTC'); } }
class Format {
    static function html2text($h, $w = 74, $t = true) { return trim(strip_tags(str_replace('<br>', "\n", $h))); }
    static function array_implode($g, $s, $a) { $o = array(); foreach ($a as $k => $v) $o[] = "$k$g$v"; return implode($s, $o); }
}
class Q { public $a; static function any($a) { $q = new Q; $q->a = $a; return $q; } }
class Banlist { static function isBanned($e) { return $e == 'bann@example.org'; } }
class ThreadEntryBody { public $b, $t; function __construct($b, $t = 'text') { $this->b = $b; $this->t = $t; } function getClean() { return $this->b; } function getType() { return $this->t; } function __toString() { return (string) $this->b; } }
class TextThreadEntryBody extends ThreadEntryBody { function __construct($b) { parent::__construct($b, 'text'); } }
class HtmlThreadEntryBody extends ThreadEntryBody { function __construct($b) { parent::__construct($b, 'html'); } }
class TicketStatus {
    static $all = array(); public $id, $name, $state;
    function __construct($i, $n, $s) { $this->id = $i; $this->name = $n; $this->state = $s; self::$all[$i] = $this; }
    static function lookup($id) { return isset(self::$all[$id]) ? self::$all[$id] : null; }
    function getId() { return $this->id; } function getName() { return $this->name; } function getState() { return $this->state; }
}
class TicketStatusList { static function getStatuses($c = array()) { return array_filter(TicketStatus::$all, function ($s) use ($c) { return in_array($s->state, $c['states']); }); } }
class Role { public $p; function __construct($p) { $this->p = $p; } function hasPerm($x) { return in_array($x, $this->p); } }
class Dept { public $id = 1; static function getDepartments() { return array(1 => 'IT-Support', 2 => 'Verwaltung'); } }
class Staff {
    static $all = array(); public $id, $name, $user, $active = true;
    function __construct($i, $n, $u) { $this->id = $i; $this->name = $n; $this->user = $u; self::$all[$i] = $this; }
    static function lookup($v) { foreach (self::$all as $s) if ($s->id === $v || $s->user === $v) return $s; return null; }
    static function getAvailableStaffMembers() { $o = array(); foreach (self::$all as $s) $o[$s->id] = $s->name; return $o; }
    function getId() { return $this->id; } function getName() { return $this->name; } function getUserName() { return $this->user; }
    function isActive() { return $this->active; } function isAvailable() { return $this->active; }
    function getDepts() { return array(1); } function canAccessDept($d) { return true; }
    function applyVisibility($q, $x = false) { $q->log[] = 'visible'; return $q; }
}
class File { public $n, $d, $t; function __construct($n, $d, $t) { $this->n = $n; $this->d = $d; $this->t = $t; } function getSize() { return strlen($this->d); } function getType() { return $this->t; } function getData() { return $this->d; } }
class Attachment {
    static $all = array(); public $id, $inline = 0, $type = 'H', $object_id, $file, $name;
    function __construct($id, $entry, $file) { $this->id = $id; $this->object_id = $entry; $this->file = $file; self::$all[$id] = $this; }
    static function lookup($id) { return isset(self::$all[$id]) ? self::$all[$id] : null; }
    function getId() { return $this->id; } function getFile() { return $this->file; } function getFilename() { return $this->name ?: $this->file->n; }
}
class Entry {
    public $id, $type, $poster, $title, $created, $body, $atts = array();
    function __construct($id, $type, $poster, $title, $created, $body) { $this->id = $id; $this->type = $type; $this->poster = $poster; $this->title = $title; $this->created = $created; $this->body = $body; }
    function getId() { return $this->id; } function getType() { return $this->type; } function getPoster() { return $this->poster; } function getTitle() { return $this->title; }
    function getCreateDate() { return $this->created; } function getBody() { return $this->body; } function getAttachments() { return $this->atts; }
}
class QS implements IteratorAggregate {
    public $rows, $log = array();
    function __construct($rows) { $this->rows = $rows; }
    function filter() { foreach (func_get_args() as $a) $this->log[] = $a; return $this; }
    function order_by() { $this->log[] = func_get_args(); return $this; }
    function limit($n) { $this->log[] = "limit $n"; return $this; } function offset($n) { $this->log[] = "offset $n"; return $this; }
    function getIterator(): Iterator { return new ArrayIterator($this->rows); }
}
class Thread {
    public $entries = array();
    function getEntries() { return new QS($this->entries); }
    function getEntry($id) { foreach ($this->entries as $e) if ($e->id == $id) return $e; return null; }
}
class Collab { public $e; function __construct($e) { $this->e = $e; } function getEmail() { return $this->e; } }
class Ticket {
    const PERM_REPLY = 'ticket.reply'; const PERM_CLOSE = 'ticket.close'; const PERM_ASSIGN = 'ticket.assign';
    static $all = array(); static $calls = array();
    public $id, $number, $subject, $status, $staff = null, $email, $thread, $visible = true, $perms = array('ticket.reply', 'ticket.close', 'ticket.assign');
    function __construct($id, $number, $subject, $status, $email) { $this->id = $id; $this->number = $number; $this->subject = $subject; $this->status = $status; $this->email = $email; $this->thread = new Thread; self::$all[$id] = $this; }
    static function objects() { return new QS(array_values(self::$all)); }
    static function lookup($id) { return self::$all[$id]; }
    static function lookupByNumber($n) { foreach (self::$all as $t) if ($t->number === (string) $n) return $t; return null; }
    function checkStaffPerm($s, $p = null) { return $this->visible; }
    function getRole($s) { return new Role($this->perms); }
    function getId() { return $this->id; } function getNumber() { return $this->number; } function getSubject() { return $this->subject; }
    function getStatus() { return $this->status; } function getStatusId() { return $this->status->id; }
    function getStaff() { return $this->staff; } function getStaffId() { return $this->staff ? $this->staff->id : 0; } function getTeam() { return null; }
    function getName() { return 'Sabine Kurz'; } function getEmail() { return $this->email; } function getDeptName() { return 'IT-Support'; } function getDeptId() { return 1; } function getDept() { return new Dept; }
    function getPriority() { return 'Normal'; } function getHelpTopic() { return null; } function getSource() { return 'Email'; }
    function getCreateDate() { return '2026-11-20 07:30:00'; } function getUpdateDate() { return '2026-11-25 06:10:00'; } function getEstDueDate() { return null; } function getCloseDate() { return null; }
    function isOverdue() { return 0; } function isAnswered() { return 1; }
    function getThread() { return $this->thread; } function getActiveCollaborators() { return array(new Collab('cc@example.org')); }
    function postReply($vars, &$errors, $alert = true, $claim = true) {
        self::$calls[] = array('reply', $vars, $alert);
        if ($vars['reply_status_id']) $this->status = TicketStatus::lookup($vars['reply_status_id']);
        $e = new Entry(50, 'R', 'Mia', '', '2026-11-25 07:00:00', $vars['response']); $this->thread->entries[] = $e; return $e;
    }
    function postNote($vars, &$errors, $poster = false, $alert = true) { self::$calls[] = array('note', $vars, $poster, $alert); $e = new Entry(51, 'N', 'Mia', $vars['title'], '2026-11-25 07:00:00', $vars['note']); $this->thread->entries[] = $e; return $e; }
    function setStatus($status, $comments = '', &$errors = array()) { if ($status->state == 'closed' && !in_array(self::PERM_CLOSE, $this->perms)) return false; $this->status = $status; self::$calls[] = array('status', $status->id, $comments); return true; }
    function unassign() { $this->staff = null; return true; }
    function logNote($t, $n, $p = 'SYSTEM', $a = true) { self::$calls[] = array('lognote', $t, $n); }
    function assignToStaff($s, $note, $alert = true) { $this->staff = $s; self::$calls[] = array('assign', $s->id, $note, $alert); return true; }
}

require INCLUDE_DIR . 'class.signal.php';
require INCLUDE_DIR . 'class.dispatcher.php';
$info = require $argv[1] . '/plugin.php';
list($file, $class) = explode(':', $info['plugin']);
require $argv[1] . '/' . $file;

// Daten
$open = new TicketStatus(1, 'Open', 'open'); new TicketStatus(2, 'Resolved', 'closed'); new TicketStatus(5, 'Deleted', 'deleted');
$me = new Staff(2, 'Mia Beispiel', 'mia'); new Staff(5, 'Tom Test', 'tom');
$t = new Ticket(7, '100101', 'Beamer flackert', $open, 's.kurz@example.org');
$e = new Entry(1, 'M', 'Sabine Kurz', 'Beamer flackert', '2026-11-20 07:30:00', new HtmlThreadEntryBody('Hallo,<br>der Beamer <b>flackert</b>.'));
$e->atts[] = new Attachment(77, 1, new File('foto.png', 'PNGDATA', 'image/png'));
$inl = new Attachment(78, 1, new File('logo.png', 'x', 'image/png')); $inl->inline = 1; $e->atts[] = $inl;
$t->thread->entries[] = $e;
new Attachment(99, 4711, new File('fremd.pdf', 'geheim', 'application/pdf'));          // gehört zu keinem Eintrag dieses Tickets
$hidden = new Ticket(8, '100999', 'Geheim', $open, 'x@example.org'); $hidden->visible = false;

$cfg = new HubApiConfig; $cfg->v = array('apikey' => 'KEY1', 'agent' => 'mia');
assert(count($cfg->getOptions()) == 4);
$plugin = new $class; $plugin->cfg = $cfg; $plugin->bootstrap();
$dispatcher = patterns('', url_post("^/tickets\.(?P<format>xml|json|email)$", array('api.tickets.php:TicketApiController', 'create')));
Signal::send('api', $dispatcher);

function call($method, $path, $body = null, $key = 'KEY1', $get = array()) {
    global $dispatcher;
    $_SERVER['REQUEST_METHOD'] = $method; $_GET = $get; $GLOBALS['PATH'] = $path;
    if ($key === null) unset($_SERVER['HTTP_X_API_KEY']); else $_SERVER['HTTP_X_API_KEY'] = $key;
    file_put_contents('php://memory', '');
    $GLOBALS['BODY'] = $body === null ? '' : json_encode($body);
    try { $dispatcher->resolve(Osticket::get_path_info()); }
    catch (Done $d) { return array($d->status, is_string($d->body) && ($j = json_decode($d->body, true)) !== null ? $j : $d->body); }
    throw new Exception("keine Antwort für $method $path");
}
// php://input lässt sich im CLI nicht füllen: Stream-Wrapper ersetzen
class InputStream { public $context; private $p = 0;
    function stream_open() { $this->p = 0; return true; } function stream_read($n) { $r = substr($GLOBALS['BODY'], $this->p, $n); $this->p += strlen($r); return $r; }
    function stream_eof() { return $this->p >= strlen($GLOBALS['BODY']); } function stream_stat() { return array(); } }
stream_wrapper_unregister('php'); stream_wrapper_register('php', 'InputStream');
function check($cond, $what) { if (!$cond) { fwrite(STDERR, "FEHLER: $what\n"); exit(1); } }

list($c, $r) = call('GET', '/hub/ping');
check($c == 200 && $r['agent']['username'] == 'mia' && $r['osticket'] == 'v1.17.7' && $r['write'] === true, 'ping');
check(call('GET', '/hub/ping', null, null)[0] == 401, 'ohne Key');
check(call('GET', '/hub/ping', null, 'ANDERER')[0] == 403, 'fremder Key');
list($c, $r) = call('GET', '/hub/meta');
check($c == 200 && count($r['statuses']) == 2 && $r['departments'] == array(array('id' => 1, 'name' => 'IT-Support')) && count($r['agents']) == 2 && $r['me'] == 2, 'meta ohne deleted-Status');
list($c, $r) = call('GET', '/hub/tickets', null, 'KEY1', array('state' => 'open', 'assigned' => 'me', 'q' => 'beamer', 'limit' => '1'));
check($c == 200 && count($r['tickets']) == 1 && $r['more'] === true && $r['tickets'][0]['number'] == '100101' && $r['tickets'][0]['created'] == '2026-11-20T07:30:00Z', 'liste');
list($c, $r) = call('GET', '/hub/tickets/100101');
check($c == 200 && $r['reply_to'] == array('s.kurz@example.org') && $r['reply_cc'] == array('cc@example.org') && $r['may']['reply'] === true, 'ticket kopf');
check(count($r['thread']) == 1 && $r['thread'][0]['type'] == 'message' && $r['thread'][0]['text'] == "Hallo,\nder Beamer flackert." && $r['thread'][0]['attachments'] == array(array('id' => 77, 'name' => 'foto.png', 'size' => 7, 'type' => 'image/png')), 'verlauf ohne Inline-Bild');
check(call('GET', '/hub/tickets/100999')[0] == 404, 'unsichtbares Ticket');
list($c, $r) = call('GET', '/hub/tickets/100101/attachments/77');
check($c == 200 && base64_decode($r['data']) == 'PNGDATA', 'anhang');
check(call('GET', '/hub/tickets/100101/attachments/99')[0] == 404, 'fremder Anhang');
list($c, $r) = call('POST', '/hub/tickets/100101/reply', array('text' => "Wir kommen Freitag.", 'status_id' => 2, 'attachments' => array(array('name' => '../a.txt', 'type' => 'text/plain', 'data' => base64_encode('hi')))));
$call = end(Ticket::$calls);
check($c == 201 && $call[0] == 'reply' && $call[2] === true && $call[1]['reply-to'] == 'all' && (string) $call[1]['response'] == 'Wir kommen Freitag.' && $call[1]['response'] instanceof TextThreadEntryBody, 'antwort');
check($call[1]['attachments'] == array(array('name' => 'a.txt', 'type' => 'text/plain', 'data' => 'hi')) && $call[1]['signature'] == 'mine' && $r['ticket']['status'] == 'Resolved', 'antwort anhang/status');
check($GLOBALS['thisstaff'] === $me, 'thisstaff gesetzt');
check(call('POST', '/hub/tickets/100101/reply', array('text' => ' '))[0] == 400, 'leere Antwort');
check(call('POST', '/hub/tickets/100101/status', array('status_id' => 5))[0] == 400, 'deleted-Status gesperrt');
list($c, $r) = call('POST', '/hub/tickets/100101/status', array('status_id' => 1, 'comment' => 'wieder auf'));
check($c == 200 && $r['previous_status_id'] == 2 && $r['ticket']['state'] == 'open', 'status');
list($c, $r) = call('POST', '/hub/tickets/100101/note', array('text' => 'intern', 'title' => 'Info'));
$call = end(Ticket::$calls);
check($c == 201 && $call[0] == 'note' && $call[2] === $me && (string) $call[1]['note'] == 'intern', 'notiz');
list($c, $r) = call('POST', '/hub/tickets/100101/assign', array('staff_id' => 5, 'note' => 'bitte übernehmen'));
check($c == 200 && $r['previous_staff_id'] == 0 && $r['ticket']['assignee_id'] == 5, 'zuweisen');
list($c, $r) = call('POST', '/hub/tickets/100101/assign', array('staff_id' => 'me'));
check($c == 200 && $r['previous_staff_id'] == 5 && $r['ticket']['assignee_id'] == 2, 'mir zuweisen');
list($c, $r) = call('POST', '/hub/tickets/100101/assign', array('staff_id' => 0));
check($c == 200 && $r['ticket']['assignee_id'] == 0, 'zuweisung aufheben');
check(call('POST', '/hub/tickets/100101/assign', array('staff_id' => 42))[0] == 400, 'unbekannter Agent');
$t->perms = array();
check(call('POST', '/hub/tickets/100101/reply', array('text' => 'x'))[0] == 403, 'ohne Antwortrecht');
$t->perms = array('ticket.reply', 'ticket.close', 'ticket.assign');
$t->email = 'bann@example.org';
check(call('POST', '/hub/tickets/100101/reply', array('text' => 'x'))[0] == 409, 'Sperrliste');
$cfg->v['readonly'] = true;
check(call('POST', '/hub/tickets/100101/note', array('text' => 'x'))[0] == 403 && call('GET', '/hub/ping')[1]['write'] === false, 'Schreibsperre');
$cfg->v['agent'] = 'gibtsnicht';
check(call('GET', '/hub/ping')[0] == 503, 'Agent fehlt');
echo "Plugin: Routen, Anmeldung, Lesen, Antwort, Notiz, Status, Zuweisung, Sperren: ok\n";
