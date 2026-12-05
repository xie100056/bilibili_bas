#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bili_bas_send2.py — 完整参数版 BAS 弹幕发送(复刻抓包请求)
参数完全照抄浏览器抓包: wbi 签名 + dm_img_* 风控指纹 + polaris 等
用法:
    python bili_bas_send2.py --video BV18m8j6gEja --dir bas_ikun_720 --seg-secs 3 [--limit 1]
"""

import argparse
import hashlib
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

MIXIN = [46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
         33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
         61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
         36, 20, 34, 44, 52]

# 抓包得到的风控指纹(复用)
DM_IMG_LIST = '[{"x":1794,"y":-414,"z":0,"timestamp":40818,"k":86,"type":0},{"x":1719,"y":-503,"z":82,"timestamp":40919,"k":64,"type":0},{"x":1687,"y":-551,"z":213,"timestamp":41020,"k":73,"type":0},{"x":1531,"y":-701,"z":39,"timestamp":41135,"k":84,"type":0},{"x":1929,"y":-303,"z":414,"timestamp":42537,"k":88,"type":0},{"x":2412,"y":-79,"z":156,"timestamp":42638,"k":108,"type":0},{"x":2729,"y":239,"z":470,"timestamp":42738,"k":65,"type":0},{"x":2937,"y":447,"z":678,"timestamp":43068,"k":89,"type":1},{"x":2806,"y":322,"z":552,"timestamp":46964,"k":92,"type":0},{"x":2922,"y":1384,"z":199,"timestamp":48141,"k":107,"type":0},{"x":3023,"y":841,"z":829,"timestamp":48243,"k":100,"type":0},{"x":2750,"y":485,"z":552,"timestamp":48343,"k":111,"type":0},{"x":3469,"y":303,"z":1145,"timestamp":48443,"k":100,"type":0},{"x":2529,"y":-1514,"z":214,"timestamp":48545,"k":95,"type":0},{"x":3896,"y":-456,"z":1542,"timestamp":48646,"k":109,"type":0},{"x":3533,"y":-1002,"z":1130,"timestamp":48746,"k":62,"type":0},{"x":3005,"y":-1955,"z":497,"timestamp":48847,"k":123,"type":0},{"x":3051,"y":-1981,"z":529,"timestamp":48947,"k":121,"type":0},{"x":2784,"y":-2450,"z":224,"timestamp":49048,"k":105,"type":0},{"x":3710,"y":-1611,"z":1135,"timestamp":49149,"k":66,"type":0},{"x":4784,"y":-587,"z":2198,"timestamp":49250,"k":93,"type":0},{"x":2682,"y":-2726,"z":92,"timestamp":49350,"k":89,"type":0},{"x":3618,"y":-1804,"z":1024,"timestamp":49459,"k":124,"type":0},{"x":3327,"y":-2110,"z":732,"timestamp":49560,"k":75,"type":0},{"x":4460,"y":-978,"z":1868,"timestamp":49687,"k":120,"type":0},{"x":5022,"y":-423,"z":2428,"timestamp":49801,"k":94,"type":0},{"x":5221,"y":-75,"z":2203,"timestamp":50691,"k":83,"type":0},{"x":3597,"y":-1168,"z":596,"timestamp":50792,"k":84,"type":0},{"x":3906,"y":114,"z":1045,"timestamp":50894,"k":82,"type":0},{"x":4835,"y":1458,"z":2063,"timestamp":50995,"k":70,"type":0},{"x":4684,"y":1351,"z":1941,"timestamp":51105,"k":123,"type":0},{"x":3489,"y":155,"z":749,"timestamp":51442,"k":85,"type":0},{"x":5624,"y":1925,"z":2852,"timestamp":51543,"k":105,"type":0},{"x":4916,"y":564,"z":2079,"timestamp":51644,"k":108,"type":0},{"x":4905,"y":183,"z":2005,"timestamp":51745,"k":112,"type":0},{"x":5725,"y":724,"z":2765,"timestamp":51846,"k":112,"type":0},{"x":5465,"y":283,"z":2473,"timestamp":51946,"k":100,"type":0},{"x":6035,"y":793,"z":3039,"timestamp":52047,"k":93,"type":0},{"x":3152,"y":-2104,"z":152,"timestamp":52147,"k":125,"type":0},{"x":7373,"y":2110,"z":4371,"timestamp":52253,"k":85,"type":0},{"x":3670,"y":-1607,"z":664,"timestamp":52366,"k":68,"type":0},{"x":7147,"y":2085,"z":3841,"timestamp":52866,"k":78,"type":0},{"x":5803,"y":2985,"z":2941,"timestamp":52968,"k":114,"type":0},{"x":6545,"y":4946,"z":4005,"timestamp":53069,"k":62,"type":0},{"x":5655,"y":4269,"z":3189,"timestamp":53169,"k":79,"type":0},{"x":7530,"y":6128,"z":5112,"timestamp":53270,"k":94,"type":0},{"x":3729,"y":2287,"z":1339,"timestamp":53370,"k":75,"type":0},{"x":6392,"y":4910,"z":4007,"timestamp":53470,"k":121,"type":0},{"x":3946,"y":2405,"z":1554,"timestamp":53571,"k":84,"type":0},{"x":7895,"y":6354,"z":5503,"timestamp":53901,"k":111,"type":1}]'
DM_IMG_STR = 'V2ViR0wgMS4wIChPcGVuR0wgRVMgMi4wIENocm9taXVtKQ'
DM_COVER_IMG_STR = 'QU5HTEUgKEludGVsLCBJbnRlbChSKSBJcmlzKFIpIFhlIEdyYXBoaWNzICgweDAwMDA0NkE2KSBEaXJlY3QzRDExIHZzXzVfMCBwc181XzAsIEQzRDExKUdvb2dsZSBJbmMuIChJbnRlbC'
DM_IMG_INTER = '{"ds":[{"t":2,"c":"YnVpLWFyZWEgYnVpLWJ1dHRvbi1ncm","p":[2019,113,738],"s":[310,562,796]}],"wh":[3430,2170,110],"of":[1974,90,117]}'
WEB_LOCATION = '1315873'
SPMID = '333.788.0.0'
FROM_SPMID = '333.1387.homepage.video_card.click'


def natural_key(s):
    s = str(s)
    return [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', s)]


def http_get_json(url, cookie):
    req = urllib.request.Request(url, headers={
        'User-Agent': UA, 'Referer': 'https://www.bilibili.com/', 'Cookie': cookie})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode('utf-8'))


def get_mixin_key(cookie):
    nav = http_get_json('https://api.bilibili.com/x/web-interface/nav', cookie)
    img = nav['data']['wbi_img']['img_url'].rsplit('/', 1)[1].split('.')[0]
    sub = nav['data']['wbi_img']['sub_url'].rsplit('/', 1)[1].split('.')[0]
    return ''.join((img + sub)[i] for i in MIXIN)[:32]


def wbi_sign(params, mixin_key):
    params = dict(sorted(params.items()))
    params = {k: ''.join(ch for ch in str(v) if ch not in "!'()*") for k, v in params.items()}
    query = urllib.parse.urlencode(params)
    params['w_rid'] = hashlib.md5((query + mixin_key).encode()).hexdigest()
    return params


def send_one(cid, aid, bvid, msg, progress_ms, cookie, csrf):
    mixin = get_mixin_key(cookie)
    query_params = wbi_sign({
        'web_location': WEB_LOCATION,
        'csrf': csrf,
        'dm_img_list': DM_IMG_LIST,
        'dm_img_str': DM_IMG_STR,
        'dm_cover_img_str': DM_COVER_IMG_STR,
        'dm_img_inter': DM_IMG_INTER,
        'wts': int(time.time()),
    }, mixin)
    url = 'https://api.bilibili.com/x/v2/dm/post?' + urllib.parse.urlencode(query_params)

    body = {
        'type': '1',
        'oid': str(cid),
        'msg': msg,
        'aid': str(aid),
        'bvid': bvid,
        'progress': str(progress_ms),
        'color': '1',
        'fontsize': '1',
        'pool': '2',
        'mode': '9',
        'rnd': '2',
        'plat': '1',
        'polaris_app_id': '100',
        'polaris_platform': '5',
        'spmid': SPMID,
        'from_spmid': FROM_SPMID,
        'statistics': '{"appId":100,"platform":5,"abtest":"","version":""}',
        'csrf': csrf,
    }
    data = urllib.parse.urlencode(body).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers={
        'User-Agent': UA,
        'Referer': 'https://www.bilibili.com/video/' + bvid,
        'Origin': 'https://www.bilibili.com',
        'Cookie': cookie,
        'Content-Type': 'application/x-www-form-urlencoded',
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode('utf-8'))


def main():
    ap = argparse.ArgumentParser(description='完整参数版 BAS 弹幕发送')
    ap.add_argument('--video', required=True)
    ap.add_argument('-c', '--cookie', default=None)
    ap.add_argument('--csrf', default=None, help='bili_jct/csrf, 不填则从 cookie 解析')
    ap.add_argument('--dir', default=None)
    ap.add_argument('files', nargs='*')
    ap.add_argument('--seg-secs', type=float, default=3.0)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--skip', type=int, default=0, help='跳过前 N 段(已发过的)')
    ap.add_argument('--pause-every', type=int, default=0, help='每发 N 条暂停一次(避限频)')
    ap.add_argument('--pause-secs', type=int, default=600, help='暂停秒数(默认600)')
    args = ap.parse_args()

    if args.cookie is None:
        cf = Path(__file__).parent / 'bili_cookie.txt'
        args.cookie = cf.read_text(encoding='utf-8').strip() if cf.exists() else ''
    csrf = args.csrf or (re.search(r'bili_jct=([0-9a-zA-Z]+)', args.cookie).group(1) if re.search(r'bili_jct=([0-9a-zA-Z]+)', args.cookie) else None)
    if not csrf:
        print('没有 csrf')
        sys.exit(1)
    print('使用 csrf:', csrf)

    m = re.search(r'BV[0-9A-Za-z]{10}', args.video)
    info = http_get_json('https://api.bilibili.com/x/web-interface/view?bvid=' + m.group(0), args.cookie)
    d = info['data']
    print('视频: %s cid=%d' % (d['title'], d['cid']))

    if args.dir:
        files = [f for f in sorted(Path(args.dir).glob('*.bas'), key=natural_key)
                 if '_full' not in f.stem]
    else:
        files = [Path(f) for f in args.files]
    if args.skip:
        files = files[args.skip:]
    if args.limit:
        files = files[:args.limit]
    print('共 %d 段' % len(files))

    ok = 0
    sent_count = 0
    for i, f in enumerate(files):
        msg = f.read_text(encoding='utf-8')
        progress = int((args.skip + i) * args.seg_secs * 1000)
        print('[%02d/%02d] %s progress=%dms 长度=%d' % (i + 1, len(files), f.name, progress, len(msg)))
        try:
            r = send_one(d['cid'], d['aid'], d['bvid'], msg, progress, args.cookie, csrf)
            retries = 0
            while r.get('code') == 36703 and retries < 3:
                print('  限频(36703), 暂停 600s 后重试...')
                time.sleep(600)
                r = send_one(d['cid'], d['aid'], d['bvid'], msg, progress, args.cookie, csrf)
                retries += 1
            if r.get('code') == 0:
                ok += 1
                print('  成功! dmid=%s' % r.get('data', {}).get('dmid_str', ''))
            else:
                print('  失败: code=%s message=%s' % (r.get('code'), r.get('message')))
                if r.get('code') in (36702, 36704, 36709, 36710, 36711, -111):
                    print('确定性错误, 停止')
                    break
        except Exception as e:
            print('  请求异常: %s' % e)
            if isinstance(e, urllib.error.HTTPError):
                print('    HTTP %s: %s' % (e.code, e.read()[:200]))
        sent_count += 1
        if args.pause_every and sent_count % args.pause_every == 0 and i != len(files) - 1:
            print('  已发 %d 条, 暂停 %d 秒避限频...' % (sent_count, args.pause_secs))
            time.sleep(args.pause_secs)
        else:
            time.sleep(5.5)
    print('完成: 成功 %d/%d' % (ok, len(files)))


if __name__ == '__main__':
    main()
