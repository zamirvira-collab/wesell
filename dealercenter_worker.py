"""One-shot DealerCenter FTPS intake. No network in preview mode."""
import argparse, csv, datetime as dt, fcntl, hashlib, json, os, re, smtplib, ssl, stat, sys, tempfile, time
from email.message import EmailMessage
from pathlib import Path
from wesell_convert_dealercenter import read_export
from wesell_partner_sync import FEED, TOKEN, MAX_BODY, normalize_snapshot
from wesell_publish_inventory import deliver

INBOX = Path('/srv/dealercenter-ftps/incoming')
LOG = Path('/var/log/vsftpd.log')
STATE = Path('/var/lib/wesell-dc')
MAX_INPUT = 32*1024*1024

def load_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= MAX_INPUT:
            raise ValueError('Expected one nonempty regular file up to 32 MiB.')
        data = stream.read(MAX_INPUT+1)
        if len(data)!=info.st_size or os.fstat(fd).st_mtime_ns != info.st_mtime_ns:
            raise ValueError('File changed during read.')
    return data,info

def build(data,account,condition,revision,encoding='utf-8-sig'):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/'export.csv'
        path.write_bytes(data)
        vehicles,_ = read_export(path,account,condition,encoding,strict_account=True)
    body = dict(mode='full',revision=revision,dealercenter_account=account,vehicles=vehicles)
    normalize_snapshot(body)
    if not any(v['status']=='active' for v in vehicles):
        raise ValueError('No active vehicles. Review required.')
    raw=json.dumps(body,separators=(',',':'),ensure_ascii=False).encode()
    if len(raw)>MAX_BODY:
        raise ValueError('Payload exceeds the 1 MiB sync limit. Do not split full exports.')
    print('Validated',len(vehicles),'rows,',sum(len(v['photo_urls']) for v in vehicles),
          'photo links,',sum(v['status']!='active' for v in vehicles),'inactive or sold')
    return raw

def completed(log,path,info):
    match=None
    with log.open(errors='replace') as stream:
        for line in stream:
            if '[dealercenter]' in line and 'UPLOAD:' in line and '"/incoming/'+path.name+'"' in line:
                match=line
    if not match or '[dealercenter] OK UPLOAD:' not in match or f', {info.st_size} bytes,' not in match:
        return False
    stamp=time.mktime(time.strptime(match[:24],'%a %b %d %H:%M:%S %Y'))
    return abs(stamp-info.st_mtime)<120

def save(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)

def scan(conf,inbox,state,log,send=deliver,live=False):
    account=conf['account']
    if not re.fullmatch('[0-9]{1,30}',account) or conf['condition'] not in ('new','used'):
        raise ValueError('Check account and fallback condition.')
    files=sorted(p for p in inbox.iterdir() if re.fullmatch(r'DealerCenter_[0-9]{8}_'+account+r'\.csv',p.name))
    if not files:
        print('Waiting for a matching DealerCenter CSV.')
        return
    path=files[-1]
    date=dt.datetime.strptime(path.name.split('_')[1],'%Y%m%d').date()
    data,info=load_file(path)
    digest=hashlib.sha256(data).hexdigest()
    print(path.name,'SHA256',digest)
    marker=state/(account+'.json')
    old=json.loads(marker.read_text()) if marker.exists() else {}
    if old.get('digest')==digest and old.get('date')==str(date):
        print('Already accepted.')
        return
    rev=info.st_mtime_ns
    raw=build(data,account,conf['condition'],rev,conf.get('encoding','utf-8-sig'))
    if not live:
        print('Preview only. No inventory published.')
        return
    if not FEED.fullmatch(conf['feed']) or not TOKEN.fullmatch(conf['token']):
        raise ValueError('Missing or invalid WE-SELL feed ID or token.')
    if not old and conf.get('first_sha256')!=digest:
        raise ValueError('Preview and approve this first CSV by its SHA256 before publishing.')
    if old and (old['feed']!=conf['feed'] or str(date)<old['date'] or rev<=old['revision']):
        raise ValueError('Changed feed or stale export.')
    if not 0 <= (dt.date.today()-date).days <= 2:
        raise ValueError('Export date outside allowed window.')
    if time.time()-info.st_mtime<90:
        print('Waiting for the file to settle.')
        return
    if not completed(log,path,info):
        raise ValueError('No matching successful FTPS upload and byte count in current log.')
    save(state/(account+'-pending.csv'),data)
    send('https://www.gowesell.com/we-sell-admin/inventory-sync/dealercenter/'+conf['feed'],conf['token'],raw)
    save(marker,json.dumps(dict(date=str(date),revision=rev,digest=digest,feed=conf['feed'])).encode())
    os.replace(state/(account+'-pending.csv'),state/(account+'-accepted.csv'))

def alert(conf,message,state):
    smtp=conf.get('smtp')
    if not smtp:
        return
    marker=state/(conf['account']+'.alert')
    if marker.exists() and time.time()-marker.stat().st_mtime<3600:
        return
    mail=EmailMessage()
    mail['From'],mail['To']=smtp['sender'],smtp['recipient']
    mail['Subject']='WE-SELL DealerCenter import needs review'
    mail.set_content('Account '+conf['account']+'\n'+message+'\nCheck journalctl -u wesell-dc.service')
    with smtplib.SMTP(smtp['host'],smtp.get('port',587),timeout=15) as server:
        server.starttls(context=ssl.create_default_context())
        server.login(smtp['user'],smtp['password'])
        server.send_message(mail)
    save(marker,b'alerted')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,default=Path('/etc/wesell-dc.json'))
    parser.add_argument('--publish',action='store_true')
    args=parser.parse_args()
    os.umask(0o077)
    if args.config.stat().st_mode & 0o077:
        sys.exit('Restrict configuration permissions to 600.')
    conf=json.loads(args.config.read_text())
    STATE.mkdir(exist_ok=True,mode=0o700)
    with (STATE/'worker.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        live=args.publish and conf.get('enabled') is True and conf.get('confirmed_full_export') is True
        try:
            scan(conf,INBOX,STATE,LOG,live=live)
        except Exception as exc:
            message=str(exc) if isinstance(exc,(ValueError,csv.Error)) else type(exc).__name__
            print('Stopped:',message,file=sys.stderr)
            if live and re.fullmatch('[0-9]{1,30}',conf['account']):
                alert(conf,message,STATE)
            return 1
    return 0

if __name__=='__main__':
    sys.exit(main())
