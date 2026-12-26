"""Owner-approved private subscriptions; never re-analyze or replay old reports."""
import json
import logging
import re
import time
import urllib.request
import urllib.error

import cards

LOG = logging.getLogger('maya')
VERSION = 'private-subscriptions-v1'


def init(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS subscribers(chat TEXT PRIMARY KEY, name TEXT, status TEXT,
        floor INTEGER NOT NULL DEFAULT 0, approved REAL NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS subscriber_meta(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS subscriber_messages(key TEXT PRIMARY KEY, chat TEXT, text TEXT,
        report TEXT, status TEXT DEFAULT 'pending', due REAL DEFAULT 0, attempts INTEGER DEFAULT 0,
        message_id INTEGER, delivered REAL);
    ''')
    with db:
        db.execute("INSERT OR IGNORE INTO subscriber_meta VALUES ('enabled',?)", (str(time.time()),))


def api(token, method, payload):
    request = urllib.request.Request('https://api.telegram.org/bot'+token+'/'+method,
        data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            return json.load(exc)
        except (ValueError, TypeError):
            return {'ok': False, 'error_code': exc.code}


def queue(db, key, chat, text, report=None):
    db.execute('INSERT OR IGNORE INTO subscriber_messages(key,chat,text,report) VALUES (?,?,?,?)',
               (key, str(chat), text, report))


def handle(db, update, owner):
    """Called in the same transaction as the update cursor; no network here."""
    m = update.get('message') or {}
    chat = str((m.get('chat') or {}).get('id', ''))
    sender = m.get('from') or {}
    if (m.get('chat') or {}).get('type') != 'private' or str(sender.get('id')) != chat or sender.get('is_bot'):
        return
    text = m.get('text', '').strip()
    if len(text) > 100 or not text.startswith('/'):
        return
    words = text.split()
    command = words[0].split('@')[0].lower()
    uid = str(update['update_id'])
    reply = lambda msg: queue(db, 'reply:'+uid, chat, msg)
    if chat == owner:
        enabled = float(db.execute("SELECT v FROM subscriber_meta WHERE k='enabled'").fetchone()[0])
        if m.get('date', 0) < enabled:
            return  # Never apply historical owner commands at first rollout.
        if command in ('/start', '/help'):
            reply('ניהול מנויים: /subscribers להצגת הרשימה. לאישור: /approve מספר. לדחייה: /reject מספר. להסרה: /remove מספר. כרטיס חברה: /card שם.')
        elif command == '/card':
            reply(cards.lookup(db, text[len(words[0]):]))
        elif command == '/subscribers':
            rows = db.execute('SELECT chat,name,status FROM subscribers ORDER BY rowid DESC LIMIT 20').fetchall()
            labels = {'pending':'ממתין לאישור','active':'מאושר','blocked':'חסום','stopped':'הופסק','rejected':'נדחה'}
            reply('מנויי הבוט:\n'+'\n'.join(f'{c} — {n} — {labels.get(s,s)}' for c,n,s in rows) if rows else 'אין בקשות הצטרפות.')
        elif command in ('/approve', '/reject', '/remove') and len(words) == 2 and re.fullmatch(r'[1-9]\d{0,18}', words[1]):
            target = words[1]
            row = db.execute('SELECT status FROM subscribers WHERE chat=?', (target,)).fetchone()
            if not row:
                reply('לא נמצאה בקשה ממספר זה. יש לבקש מהמצטרף לשלוח /start לבוט.')
            elif command == '/approve' and row[0] == 'pending':
                floor = db.execute('SELECT COALESCE(MAX(rowid),0) FROM outbox').fetchone()[0]
                db.execute("UPDATE subscribers SET status='active',floor=?,approved=? WHERE chat=?", (floor,time.time(),target))
                queue(db,'approved:'+uid,target,'ההצטרפות אושרה. תקבל דיווחים חדשים מעתה. להפסקה: /stop')
                reply('המנוי אושר. יישלחו אליו רק דיווחים חדשים מעתה.')
            elif command in ('/reject','/remove'):
                db.execute("UPDATE subscribers SET status='rejected' WHERE chat=?", (target,))
                db.execute("UPDATE subscriber_messages SET status='cancelled' WHERE chat=? AND status='pending'", (target,))
                reply('המנוי הוסר או בקשתו נדחתה.')
            else:
                reply('אין בקשה ממתינה לאישור עבור מספר זה.')
        return
    if command == '/start':
        row = db.execute('SELECT status FROM subscribers WHERE chat=?', (chat,)).fetchone()
        if row and row[0] in ('active','pending','rejected'):
            reply({'active':'אתה רשום לקבלת דיווחים. להפסקה: /stop', 'pending':'בקשתך ממתינה לאישור מנהל הבוט.', 'rejected':'הבקשה נדחתה. פנה למנהל הבוט.'}[row[0]])
            return
        name = ' '.join(str(sender.get(k) or '') for k in ('first_name','last_name','username'))
        name = ''.join(c for c in name if c.isprintable())[:60]
        db.execute("INSERT INTO subscribers(chat,name,status) VALUES (?,?,'pending') ON CONFLICT(chat) DO UPDATE SET name=excluded.name,status='pending'", (chat,name))
        queue(db,'request:'+uid,owner,f'בקשת הצטרפות לדיווחי מאיה\nשם בטלגרם (לא אימות זהות): {name}\nמספר משתמש: {chat}\nלאישור שלח: /approve {chat}\nלדחייה: /reject {chat}')
        reply('בקשת ההצטרפות נשלחה למנהל הבוט. דיווחים יישלחו רק לאחר אישורו.')
    elif command == '/stop':
        db.execute("UPDATE subscribers SET status='stopped' WHERE chat=?", (chat,))
        db.execute("UPDATE subscriber_messages SET status='cancelled' WHERE chat=? AND status='pending'", (chat,))
        reply('קבלת הדיווחים הופסקה. לחידוש ובקשת אישור מחדש: /start')


def resolve_owner(token, destination):
    destination = str(destination).strip()
    if re.fullmatch(r'[1-9]\d{0,18}', destination):
        return destination
    # Existing destination may be a group/channel: only its creator can approve.
    result = api(token, 'getChatAdministrators', {'chat_id': destination})
    creators = [x.get('user', {}) for x in result.get('result', [])
                if x.get('status') == 'creator' and not x.get('user', {}).get('is_bot')]
    if result.get('ok') and len(creators) == 1 and creators[0].get('id'):
        return str(creators[0]['id'])
    return None


def poll(state, token, owner):
    db = state.db
    init(db)
    owner = resolve_owner(token, owner)
    if not owner:
        LOG.warning('Subscription owner could not be verified; approvals disabled')
        return
    with db:
        db.execute("INSERT OR REPLACE INTO subscriber_meta VALUES ('owner',?)", (owner,))
    row = db.execute("SELECT v FROM subscriber_meta WHERE k='offset'").fetchone()
    result = api(token, 'getUpdates', {'offset':int(row[0]) if row else 0, 'limit':100, 'timeout':10, 'allowed_updates':['message']})
    if not result.get('ok'):
        LOG.warning('Subscription polling failed HTTP=%s', result.get('error_code'))
        return
    for update in result.get('result', []):
        with db:
            handle(db, update, str(owner))
            db.execute("INSERT OR REPLACE INTO subscriber_meta VALUES ('offset',?)", (str(update['update_id']+1),))
    if not db.execute("SELECT 1 FROM subscriber_meta WHERE k='poll_verified'").fetchone():
        with db: db.execute("INSERT INTO subscriber_meta VALUES ('poll_verified','1')")
        LOG.info('Private subscription polling connected; approval restricted to owner')
    if result.get('result'):
        LOG.info('Subscription updates processed count=%d', len(result['result']))


def fanout(db, max_age=21600):
    """Copy only owner-confirmed alerts created after approval; no historical backlog."""
    with db:
        rows = db.execute("SELECT s.chat,o.id,o.text FROM subscribers s JOIN outbox o ON o.rowid>s.floor "
            "JOIN timing t ON t.id=o.id WHERE s.status='active' AND o.status='sent' "
            "AND t.ready>=s.approved AND t.received>=? AND instr(o.id,':')=0", (time.time()-max_age,)).fetchall()
        for chat,rid,text in rows:
            queue(db,'alert:'+chat+':'+rid,chat,text,rid)


def deliver(state, token, owner, max_age=21600):
    db = state.db
    init(db)
    owner_row = db.execute("SELECT v FROM subscriber_meta WHERE k='owner'").fetchone()
    owner = owner_row[0] if owner_row else str(owner).strip()
    fanout(db,max_age)
    # One bounded request per tick, independent of the owner's delivery worker.
    row = db.execute("SELECT key,chat,text,report,attempts FROM subscriber_messages WHERE status='pending' AND due<=? ORDER BY rowid LIMIT 1", (time.time(),)).fetchone()
    if not row:
        return
    key,chat,text,rid,attempts = row
    if rid:
        allowed = db.execute("SELECT 1 FROM subscribers WHERE chat=? AND status='active'",(chat,)).fetchone()
        fresh = db.execute('SELECT 1 FROM timing WHERE id=? AND received>=?',(rid,time.time()-max_age)).fetchone()
        if not allowed or not fresh:
            with db: db.execute("UPDATE subscriber_messages SET status='cancelled' WHERE key=?",(key,))
            return
    try:
        result = api(token,'sendMessage',{'chat_id':chat,'text':text,'link_preview_options':{'is_disabled':True}})
    except (OSError, ValueError):
        result = {'ok':False}
    with db:
        if result.get('ok') is True:
            db.execute("UPDATE subscriber_messages SET status='sent',message_id=?,delivered=? WHERE key=?", ((result.get('result') or {}).get('message_id'),time.time(),key))
            if rid: LOG.info('Subscriber alert %s delivered receipt=%s',rid,(result.get('result') or {}).get('message_id'))
        elif result.get('error_code') == 403 and chat != str(owner):
            db.execute("UPDATE subscribers SET status='blocked' WHERE chat=?",(chat,))
            db.execute("UPDATE subscriber_messages SET status='cancelled' WHERE chat=? AND status='pending'",(chat,))
            LOG.warning('Subscriber blocked bot; their queue disabled')
        else:
            delay = max(30,min(3600,30*2**min(attempts,7)),int((result.get('parameters') or {}).get('retry_after') or 0))
            db.execute('UPDATE subscriber_messages SET attempts=attempts+1,due=? WHERE key=?',(time.time()+delay,key))
            LOG.warning('Subscriber delivery deferred report=%s HTTP=%s',rid or 'control',result.get('error_code'))
