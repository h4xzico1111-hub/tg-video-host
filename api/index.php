<?php
// Single file manga API: koi UI, database ya cache file nahi
header('Access-Control-Allow-Origin: *');
header('Access-Control-Allow-Methods: GET, OPTIONS');
header('Access-Control-Allow-Headers: *');
if (($_SERVER['REQUEST_METHOD'] ?? '') === 'OPTIONS') { http_response_code(204); exit; }
error_reporting(E_ALL);
ini_set('display_errors', '0');
set_time_limit(60);
const SITE = 'https://hindimanhwa.com';

function fetchUrl($url, $post = false, $referer = '') {
    if (!function_exists('curl_init')) return '';
    $ch = curl_init($url);
    curl_setopt_array($ch, [
        CURLOPT_RETURNTRANSFER => true, CURLOPT_FOLLOWLOCATION => true,
        CURLOPT_TIMEOUT => 20, CURLOPT_CONNECTTIMEOUT => 10, CURLOPT_ENCODING => '',
        CURLOPT_SSL_VERIFYPEER => false, CURLOPT_SSL_VERIFYHOST => 0,
        CURLOPT_USERAGENT => 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 Chrome/124.0 Mobile Safari/537.36',
        CURLOPT_REFERER => $referer ?: SITE . '/',
    ]);
    if ($post) {
        curl_setopt($ch, CURLOPT_POST, true);
        curl_setopt($ch, CURLOPT_POSTFIELDS, '');
        curl_setopt($ch, CURLOPT_HTTPHEADER, ['X-Requested-With: XMLHttpRequest']);
    }
    $res = curl_exec($ch);
    $code = (int)curl_getinfo($ch, CURLINFO_HTTP_CODE);
    curl_close($ch);
    return ($res === false || $code >= 400) ? '' : $res;
}
function xp($html) {
    $dom = new DOMDocument();
    libxml_use_internal_errors(true);
    $dom->loadHTML('<?xml encoding="utf-8" ?>' . ($html ?: '<html></html>'));
    libxml_clear_errors();
    return new DOMXPath($dom);
}
function clean($u) { return trim(str_replace(["\r", "\n", "\t"], '', (string)$u)); }
function encUrl($u) { return preg_replace_callback('/[^\x21-\x7E]/', function($m) { return rawurlencode($m[0]); }, clean($u)); }
function imageData($u) {
    $d = fetchUrl(encUrl($u));
    $info = $d === '' ? false : @getimagesizefromstring($d);
    $mime = $info ? $info['mime'] : '';
    if (!$mime && substr($d, 4, 8) === 'ftypavif') $mime = 'image/avif';
    return $mime ? [$d, $mime] : null;
}
function coversOf($html) {
    $x = xp($html);
    $out = [];
    foreach (["//div[contains(@class,'summary_image')]//img/@data-src", "//div[contains(@class,'summary_image')]//img/@src",
              "//meta[@property='og:image']/@content", "//meta[@name='twitter:image']/@content"] as $q) {
        foreach ($x->query($q) as $n) {
            $u = clean($n->nodeValue);
            if (!preg_match('#^https?://#', $u) || strpos($u, 'dflazy') !== false) continue;
            $out[] = $u;
            $out[] = preg_replace('/-\d+x\d+(\.\w+)$/', '$1', $u); // poori size wali
        }
    }
    return array_unique($out);
}
function enc($path) { return implode('/', array_map('rawurlencode', explode('/', $path))); }
function safe($s) {
    $s = is_string($s) ? trim($s, '/') : '';
    return preg_match('#(^|/)\.\.?(/|$)|[?\#\\\\]#', $s) ? '' : $s;
}
function mangaUrl($slug) { return SITE . '/manga/' . enc($slug) . '/'; }
function nice($slug) { return ucwords(str_replace('-', ' ', $slug)); }
function chapterPath($url, $slug) {
    $p = urldecode((string)parse_url(clean($url), PHP_URL_PATH));
    $base = '/manga/' . $slug . '/';
    $i = stripos($p, $base);
    return $i === false ? '' : trim(substr($p, $i + strlen($base)), '/');
}
function listManga() {
    preg_match_all('#<loc>\s*https?://hindimanhwa\.com/manga/([^/<\s]+)/?\s*</loc>#i', fetchUrl(SITE . '/wp-manga-sitemap.xml'), $m);
    return array_unique(array_map('urldecode', $m[1]));
}
function chaptersOf($html, $slug) {
    $q = "//li[contains(@class,'wp-manga-chapter')]/a";
    $links = xp($html)->query($q);
    if (!$links->length) $links = xp(fetchUrl(mangaUrl($slug) . 'ajax/chapters/', true, mangaUrl($slug)))->query($q);
    $out = [];
    foreach ($links as $a) {
        $path = chapterPath($a->getAttribute('href'), $slug);
        if ($path !== '') $out[$path] = trim(preg_replace('/\s+/u', ' ', $a->textContent));
    }
    return array_reverse($out, true); // Chapter 1 pehle
}

function chapterData($slug, $ch) {
    $x = xp(fetchUrl(SITE . '/manga/' . enc($slug) . '/' . enc($ch) . '/'));
    $images = []; $nav = ['prev_page' => '', 'next_page' => ''];
    foreach ($x->query("//img[contains(@class,'wp-manga-chapter-img')]") as $img) {
        $src = clean($img->getAttribute('data-src') ?: $img->getAttribute('src'));
        if (preg_match('#^https?://#', $src)) $images[] = $src;
    }
    foreach ($nav as $class => $v) {
        $a = $x->query("//a[contains(@class,'$class')]")->item(0);
        if ($a) $nav[$class] = chapterPath($a->getAttribute('href'), $slug);
    }
    return [$images, $nav['prev_page'], $nav['next_page']];
}

// ---------- images ----------
function sendImage($img) {
    if (!$img) { http_response_code(404); exit; }
    header('Content-Type: ' . $img[1]);
    header('Cache-Control: no-store');
    echo $img[0];
    exit;
}
// "Indian Sex Stories" wala poster: rang se pehchaan (PHP GD chahiye)
function isBanned($data) {
    if (!function_exists('imagecreatefromstring') || !($src = @imagecreatefromstring($data))) return false;
    $w = imagesx($src); $h = imagesy($src);
    $k = max(60 / $w, 80 / $h);
    $im = imagecreatetruecolor(60, 80);
    imagecopyresampled($im, $src, (int)((60 - $w * $k) / 2), (int)((80 - $h * $k) / 2), 0, 0, (int)ceil($w * $k), (int)ceil($h * $k), $w, $h);
    $hit = 0;
    foreach ([[3,4],[56,4],[3,60],[30,16],[30,64],[6,72]] as $p) {
        $c = imagecolorat($im, $p[0], $p[1]);
        if (abs((($c >> 16) & 255) - 146) < 28 && abs((($c >> 8) & 255) - 120) < 28 && abs(($c & 255) - 43) < 28) $hit++;
    }
    return $hit >= 5;
}
if (isset($_GET['cover'])) {
    $s = safe($_GET['cover']);
    $img = null;
    foreach ($s ? coversOf(fetchUrl(mangaUrl($s))) : [] as $c) {
        if ($img = imageData($c)) break;
    }
    if ($img && isBanned($img[0])) { http_response_code(410); exit; }
    sendImage($img);
}
if (isset($_GET['img'])) {
    $u = is_string($_GET['img']) ? $_GET['img'] : '';
    if (!preg_match('#^https?://(www\.)?hindimanhwa\.com/wp-content/#i', $u)) { http_response_code(400); exit; }
    sendImage(imageData($u));
}

// ---------- API (JSON) ----------
function out($data, $code = 200) {
    http_response_code($code);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    echo json_encode(['ok' => $code === 200, 'data' => $data], JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE);
    exit;
}
$https = (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off') || ($_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '') === 'https';
$base = ($https ? 'https://' : 'http://') . $_SERVER['HTTP_HOST'] . $_SERVER['SCRIPT_NAME'];

$a = $_GET['api'] ?? '';
$m = safe($_GET['manga'] ?? '');
$c = safe($_GET['ch'] ?? '');

if ($a === '') {
    out([
        'list' => $base . '?api=list',
        'chapters' => $base . '?api=chapters&manga=SLUG',
        'images' => $base . '?api=images&manga=SLUG&ch=CHAPTER',
    ]);
}
$data = [];
if ($a === 'list') {
    foreach (listManga() as $x) $data[] = ['slug' => $x, 'title' => nice($x), 'cover' => $base . '?cover=' . rawurlencode($x)];
} elseif ($a === 'chapters' && $m !== '') {
    foreach (chaptersOf(fetchUrl(mangaUrl($m)), $m) as $path => $name) $data[] = ['ch' => (string)$path, 'name' => $name];
} elseif ($a === 'images' && $m !== '' && $c !== '') {
    foreach (chapterData($m, $c)[0] as $u) $data[] = ['url' => $u, 'proxy' => $base . '?img=' . rawurlencode($u)];
} else {
    out([], 400);
}
out($data, $data ? 200 : 502);
