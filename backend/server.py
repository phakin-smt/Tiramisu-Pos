import base64
import hashlib
import os
import hmac
import json
import re
import secrets
import threading
import time
from io import BytesIO
from datetime import date
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from flask import Flask, jsonify, redirect, request, send_file, send_from_directory, session
import qrcode
from qrcode.constants import ERROR_CORRECT_M
from werkzeug.exceptions import NotFound
from database import ROOT, connect_db, execute, init_schema, is_postgres, transaction
from promptpay_qr import PromptPayError, generate_promptpay_payload, promptpay_merchant_account_info

app = Flask(__name__, static_folder=None)
VANILLA_ROOT = ROOT / 'vanilla'
REACT_ROOT = ROOT / 'frontend' / 'dist'
BANGKOK_TZ = ZoneInfo(os.getenv('APP_TIMEZONE', 'Asia/Bangkok'))
app.secret_key = os.getenv('SECRET_KEY') or secrets.token_hex(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Strict',
    SESSION_COOKIE_SECURE=os.getenv('VERCEL') == '1',
    PERMANENT_SESSION_LIFETIME=timedelta(
        minutes=int(os.getenv('SESSION_MINUTES', '480'))
    ),
)
LOGIN_ATTEMPTS = {}
LOGIN_ATTEMPTS_LOCK = threading.Lock()
LOGIN_LIMIT = 5
LOGIN_WINDOW_SECONDS = 300
PAYMENT_METHODS = {'cash', 'transfer'}
# A menu picture arrives already shrunk by the browser. The ceiling is a guard
# against an unshrunk camera original, not a quality setting.
PRODUCT_IMAGE_TYPES = {'image/webp', 'image/jpeg', 'image/png'}
PRODUCT_IMAGE_MAX_BYTES = 400 * 1024
# A shop's own payment QR. The ceiling is higher than a menu picture's because a
# QR has to survive being scanned across a counter: the browser keeps it larger
# and encodes it losslessly, and compression artefacts on the finder patterns
# cost more than the bytes do.
PAYMENT_QR_MAX_BYTES = 600 * 1024
STOCK_REVIEW_NOTE = 'ตรวจสอบสต็อก (Sync ออฟไลน์):'
# Machine-readable reference_type for reconciliation movements. Existing values
# ('order', 'giveaway', 'waste', 'correction', 'daily_prep') keep their meaning.
STOCK_RECONCILIATION_REASON = 'offline_stock_reconciliation'
STOCK_RECONCILIATION_NOTE = 'ตรวจนับจริงหลัง Sync ออฟไลน์:'
VERIFIED_STOCK_ERROR = 'ยอดตรวจนับต้องเป็นจำนวนเต็มตั้งแต่ 0 ขึ้นไป'
CATEGORY_ICONS = {'Tiramisu':'🍮', 'Cheesecake':'🍰', 'Doughnut':'🍩'}
DEFAULT_ICON = '🧁'
STOCK_REASONS = {
 'prepare':('stock_in','daily_prep',1,'เตรียมขายวันนี้'),
 'undo_prepare':('stock_in','daily_prep',-1,'ยกเลิกเตรียมขายวันนี้'),
 'giveaway':('stock_out','giveaway',-1,'แถมลูกค้า'),
 'undo_giveaway':('stock_out','giveaway',1,'ยกเลิกแถมลูกค้า'),
 'waste':('stock_out','waste',-1,'ของเสีย/หมดอายุ'),
 'undo_waste':('stock_out','waste',1,'ยกเลิกของเสีย'),
 'correction':('adjust','correction',None,'ปรับยอดสต็อก')}

def number(value): return float(value) if isinstance(value, Decimal) else value
def error(message,status=400): return jsonify(error=message),status

def iso_date(value):
 if isinstance(value,datetime): return value.date().isoformat()
 if isinstance(value,date): return value.isoformat()
 return str(value)

def bangkok_today():
 return datetime.now(BANGKOK_TZ).date()

def local_day_bounds(report_date):
 start=datetime.combine(date.fromisoformat(report_date),datetime.min.time(),tzinfo=BANGKOK_TZ)
 end=start+timedelta(days=1)
 if is_postgres(): return start.astimezone(timezone.utc),end.astimezone(timezone.utc)
 return start.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),end.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')

def local_timestamp(value):
 if isinstance(value,datetime): parsed=value
 else:
  try: parsed=datetime.fromisoformat(str(value))
  except (TypeError,ValueError): return str(value)
 if parsed.tzinfo is None: parsed=parsed.replace(tzinfo=timezone.utc)
 return parsed.astimezone(BANGKOK_TZ).isoformat()

def auth_configured():
 return bool(os.getenv('POS_PIN')) and bool(os.getenv('SECRET_KEY'))

def client_key():
 return request.remote_addr or 'unknown'

def is_rate_limited(key):
 now=time.monotonic()
 with LOGIN_ATTEMPTS_LOCK:
  attempts=[stamp for stamp in LOGIN_ATTEMPTS.get(key,[]) if now-stamp<LOGIN_WINDOW_SECONDS]
  LOGIN_ATTEMPTS[key]=attempts
  return len(attempts)>=LOGIN_LIMIT

def record_failed_login(key):
 with LOGIN_ATTEMPTS_LOCK:
  LOGIN_ATTEMPTS.setdefault(key,[]).append(time.monotonic())

# Endpoints that answer before a store has been chosen: signing in, asking which
# stores exist, choosing one, and configuration that is not store-specific.
STORELESS_API={'/api/health','/api/auth/login','/api/auth/status','/api/auth/logout',
 '/api/stores','/api/auth/select-store','/api/payment-qr','/api/offline-payment-config'}

def active_stores():
 return [{'id':r['id'],'code':r['code'],'name':r['name'],'logoUrl':r['logo_url']}
         for r in rows('SELECT id,code,name,logo_url FROM stores WHERE is_active=1 ORDER BY id')]

def current_store():
 """The store this request works on. Read from the signed session, never the client."""
 return session.get('store_id')

def adopt_only_store():
 """Give a session without a store the only one there is.

 Sessions created before store selection existed -- including every cashier
 already signed in when this ships -- carry no store. While one shop exists
 there is nothing to ask them, so they keep working instead of being turned
 away. Once a second store is added this stops matching and the selector
 becomes the way in.
 """
 if session.get('store_id'): return
 stores=active_stores()
 if len(stores)==1: session['store_id']=stores[0]['id']

@app.before_request
def protect_private_routes():
 public_api={'/api/health','/api/auth/login','/api/auth/status'}
 protected_qr=request.path in {'/api/payment-qr','/assets/promptpay-qr.jpg'}
 if (request.path.startswith('/api/') and request.path not in public_api) or protected_qr:
  if not session.get('authenticated'):
   return error('กรุณาเข้าสู่ระบบใหม่',401)
 if request.path.startswith('/api/') and request.path not in STORELESS_API:
  adopt_only_store()
  if not current_store():
   return error('กรุณาเลือกร้านก่อนใช้งาน',409)

@app.get('/api/auth/status')
def auth_status():
 return jsonify(authenticated=bool(session.get('authenticated')),configured=auth_configured())

@app.post('/api/auth/login')
def login():
 if not auth_configured():
  return error('ระบบ PIN ยังไม่ได้ตั้งค่า',503)
 key=client_key()
 if is_rate_limited(key):
  return error('ลอง PIN ผิดหลายครั้ง กรุณารอ 5 นาที',429)
 supplied=str((request.get_json(silent=True) or {}).get('pin',''))
 if not hmac.compare_digest(supplied,os.environ['POS_PIN']):
  record_failed_login(key)
  return error('PIN ไม่ถูกต้อง',401)
 with LOGIN_ATTEMPTS_LOCK:
  LOGIN_ATTEMPTS.pop(key,None)
 session.clear()
 session['authenticated']=True
 session.permanent=True
 # With a single shop there is nothing to choose, so the session is ready to use
 # immediately -- the selector only appears once a second store exists.
 stores=active_stores()
 if len(stores)==1: session['store_id']=stores[0]['id']
 return jsonify(authenticated=True,stores=stores,storeId=current_store())

@app.get('/api/stores')
def list_stores():
 return jsonify(stores=active_stores(),storeId=current_store())

@app.get('/api/pricing-rules')
def pricing_rules():
 """The automatic discounts this store applies.

 The bundle deliberately triggers on unit price, not category: at the dessert
 shop any 69 baht item counts towards three-for-200. Holding the rule against
 the store is what stops it reaching a shop that never agreed to it.
 """
 result=rows('SELECT bundle_unit_price,bundle_quantity,bundle_price,wholesale_category,wholesale_discount FROM stores WHERE id=?',(current_store(),))
 if not result: return error('ไม่พบร้านนี้',404)
 store=result[0]
 bundle=None
 if store['bundle_unit_price'] is not None and store['bundle_quantity'] and store['bundle_price'] is not None:
  bundle={'unitPrice':number(store['bundle_unit_price']),'quantity':store['bundle_quantity'],'price':number(store['bundle_price'])}
 wholesale=None
 if store['wholesale_category'] and store['wholesale_discount'] is not None:
  wholesale={'category':store['wholesale_category'],'discountPerItem':number(store['wholesale_discount'])}
 return jsonify(storeId=current_store(),bundle=bundle,wholesale=wholesale)

@app.post('/api/auth/select-store')
def select_store():
 payload=request.get_json(silent=True) or {}
 try: store_id=int(payload.get('storeId'))
 except (TypeError,ValueError): return error('กรุณาเลือกร้าน')
 if store_id not in {store['id'] for store in active_stores()}: return error('ไม่พบร้านนี้',404)
 session['store_id']=store_id
 return jsonify(storeId=store_id)

@app.post('/api/auth/logout')
def logout():
 session.clear()
 return jsonify(authenticated=False)

@app.get('/api/payment-qr')
def payment_qr():
 """The code this shop's customer scans, whichever kind it is.

 One endpoint rather than two because the till must not have to ask which kind
 first: that is a second round trip at the counter, and a till working from a
 stale answer would show the shared QR to a shop that has since uploaded its
 own -- money into somebody else's account, invisible until the day is
 reconciled short. The header says whether the amount is inside the code, since
 only the generated one can carry it.
 """
 own=store_payment_qr_row(current_store())
 if own is not None:
  response=send_file(BytesIO(bytes(own['data'])),mimetype=own['content_type'])
  response.headers['X-Payment-QR-Amount']='manual'
  response.headers['Cache-Control']='private, no-store'
  response.headers['X-Content-Type-Options']='nosniff'
  return response
 promptpay_id=os.getenv('PROMPTPAY_ID','').strip()
 if not promptpay_id:
  return error('ระบบพร้อมเพย์ยังไม่ได้ตั้งค่า',503)
 try:
  payload=generate_promptpay_payload(promptpay_id,request.args.get('amount'))
 except PromptPayError:
  return error('ยอดชำระหรือเลขพร้อมเพย์ไม่ถูกต้อง')
 qr=qrcode.QRCode(version=None,error_correction=ERROR_CORRECT_M,box_size=10,border=4)
 qr.add_data(payload)
 qr.make(fit=True)
 image=qr.make_image(fill_color='black',back_color='white')
 output=BytesIO()
 image.save(output,format='PNG')
 output.seek(0)
 response=send_file(
  output,
  mimetype='image/png',
 )
 response.headers['X-Payment-QR-Amount']='embedded'
 response.headers['Cache-Control']='private, no-store'
 response.headers['X-Content-Type-Options']='nosniff'
 return response

def store_payment_qr_row(store_id):
 found=rows('SELECT content_type,checksum,data FROM store_payment_qr WHERE store_id=?',(store_id,))
 return found[0] if found else None

def store_payment_qr_checksum(store_id):
 found=rows('SELECT checksum FROM store_payment_qr WHERE store_id=?',(store_id,))
 return found[0]['checksum'] if found else None

def store_payment_qr_url(checksum):
 """Where this shop's QR lives, or None for a shop that shows the generated one."""
 return '/api/store/payment-qr?v={}'.format(checksum) if checksum else None

@app.get('/api/store/payment-qr')
def store_payment_qr():
 row=store_payment_qr_row(current_store())
 if row is None: return error('ร้านนี้ยังไม่ได้ตั้ง QR รับเงิน',404)
 tag='"{}"'.format(row['checksum'])
 if request.headers.get('If-None-Match')==tag: response=app.response_class(status=304)
 else: response=send_file(BytesIO(bytes(row['data'])),mimetype=row['content_type'])
 response.headers['ETag']=tag
 # The address names these exact bytes, so a replaced QR arrives somewhere else
 # and no till can scan yesterday's. Private: this is how the shop gets paid.
 response.headers['Cache-Control']='private, max-age=31536000, immutable'
 response.headers['X-Content-Type-Options']='nosniff'
 return response

@app.put('/api/store/payment-qr')
def set_store_payment_qr():
 payload=request.get_json(silent=True) or {}
 content_type,blob,problem=decode_uploaded_image(payload.get('image'),PAYMENT_QR_MAX_BYTES)
 if problem: return error(problem)
 checksum=hashlib.sha256(blob).hexdigest()[:16]
 store=current_store()
 with transaction() as (_,cursor):
  execute(cursor,'DELETE FROM store_payment_qr WHERE store_id=?',(store,))
  execute(cursor,"INSERT INTO store_payment_qr (store_id,content_type,byte_size,checksum,data,updated_at) VALUES (?,?,?,?,?,datetime('now'))",(store,content_type,len(blob),checksum,blob))
 return jsonify(storeId=store,imageUrl=store_payment_qr_url(checksum),byteSize=len(blob))

@app.delete('/api/store/payment-qr')
def delete_store_payment_qr():
 store=current_store()
 with transaction() as (_,cursor):
  execute(cursor,'DELETE FROM store_payment_qr WHERE store_id=?',(store,))
 return jsonify(storeId=store,imageUrl=None)

def rows(query,params=()):
 connection=connect_db()
 try: return execute(connection.cursor(),query,params).fetchall()
 finally: connection.close()

# Thai notes and coins a drawer holds. Mirrors frontend/src/domain/openingFloat.ts.
FLOAT_DENOMINATIONS=(1000,500,100,50,20,10,5,2,1)
MAX_DENOMINATION_COUNT=9999

def parse_denominations(raw):
 """Read a {"100": 5, ...} count. Returns (counts or None, error message or None)."""
 if raw is None: return None,None
 if not isinstance(raw,dict): return None,'จำนวนแบงก์และเหรียญไม่ถูกต้อง'
 counts={}
 for key,value in raw.items():
  if not isinstance(key,str) or not key.isdecimal() or int(key) not in FLOAT_DENOMINATIONS or str(int(key))!=key: return None,'ชนิดเงินไม่ถูกต้อง'
  if isinstance(value,bool) or not isinstance(value,int) or value<0 or value>MAX_DENOMINATION_COUNT: return None,'จำนวนแบงก์และเหรียญไม่ถูกต้อง'
  if value: counts[int(key)]=value
 return (counts or None),None

def stored_denominations(text):
 if not text: return None
 try: counts=json.loads(text)
 except ValueError: return None
 return counts if isinstance(counts,dict) and counts else None

def cash_day_response(store,report_date):
 result=rows('SELECT opening_float,denominations FROM cash_days WHERE store_id=? AND report_date=?',(store,report_date))
 if not result: return {'date':report_date,'openingFloat':None,'denominations':None}
 return {'date':report_date,'openingFloat':number(result[0]['opening_float']),'denominations':stored_denominations(result[0]['denominations'])}

@app.get('/api/cash-day')
def get_cash_day():
 return jsonify(cash_day_response(current_store(),bangkok_today().isoformat()))

@app.put('/api/cash-day')
def update_cash_day():
 payload=request.get_json(silent=True) or {}
 raw=payload.get('openingFloat')
 if isinstance(raw,bool) or raw is None: return error('จำนวนเงินทอนตั้งต้นไม่ถูกต้อง')
 try: amount=Decimal(str(raw))
 except Exception: return error('จำนวนเงินทอนตั้งต้นไม่ถูกต้อง')
 if not amount.is_finite() or amount<0: return error('จำนวนเงินทอนตั้งต้นต้องไม่ติดลบ')
 if amount>Decimal('9999999999.99'): return error('จำนวนเงินทอนตั้งต้นสูงเกินไป')
 amount=amount.quantize(Decimal('0.01'))
 counts,problem=parse_denominations(payload.get('denominations'))
 if problem: return error(problem)
 # A count that no longer adds up to the total would come back as a breakdown
 # of money the drawer does not hold.
 if counts and sum(value*count for value,count in counts.items())!=amount: return error('ยอดรวมไม่ตรงกับจำนวนแบงก์และเหรียญที่นับ')
 stored={str(value):counts[value] for value in FLOAT_DENOMINATIONS if value in counts} if counts else None
 report_date=bangkok_today().isoformat()
 with transaction() as (_,cursor):
  execute(cursor,"""INSERT INTO cash_days (store_id,report_date,opening_float,denominations) VALUES (?,?,?,?)
   ON CONFLICT(store_id,report_date) DO UPDATE SET opening_float=excluded.opening_float,denominations=excluded.denominations,updated_at=CURRENT_TIMESTAMP""",(current_store(),report_date,number(amount),json.dumps(stored) if stored else None))
 return jsonify(date=report_date,openingFloat=number(amount),denominations=stored)

def apply_due_stock_plans(cursor,store,today):
 due=execute(cursor,"SELECT id,product_id,quantity FROM stock_plans WHERE store_id=? AND status='pending' AND plan_date<=?",(store,today)).fetchall()
 for plan in due:
  execute(cursor,'UPDATE products SET stock_qty=stock_qty+?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(plan['quantity'],plan['product_id']))
  execute(cursor,"INSERT INTO stock_movements (store_id,product_id,movement_type,quantity,reference_type,reference_id,note) VALUES (?,?,'stock_in',?,'daily_prep',?,'แผนเตรียมล่วงหน้า')",(store,plan['product_id'],plan['quantity'],str(plan['id'])))
  execute(cursor,"UPDATE stock_plans SET status='applied',applied_at=CURRENT_TIMESTAMP WHERE id=?",(plan['id'],))

def ensure_daily_plans_applied():
 with transaction() as (_,cursor):
  apply_due_stock_plans(cursor,current_store(),bangkok_today().isoformat())

def movement_summary(connection,store,report_date):
 start,end=local_day_bounds(report_date)
 result=execute(connection.cursor(),'SELECT product_id,movement_type,reference_type,SUM(quantity) total_qty FROM stock_movements WHERE store_id=? AND created_at>=? AND created_at<? GROUP BY product_id,movement_type,reference_type',(store,start,end)).fetchall()
 summary={}
 for row in result:
  bucket=summary.setdefault(row['product_id'],{'prepared':0,'sold':0,'giveaway':0,'waste':0})
  if row['movement_type']=='stock_in' and row['reference_type']=='daily_prep': bucket['prepared']+=row['total_qty']
  elif row['movement_type']=='sale': bucket['sold']-=row['total_qty']
  elif row['reference_type']=='giveaway': bucket['giveaway']-=row['total_qty']
  elif row['reference_type']=='waste': bucket['waste']-=row['total_qty']
 return summary

@app.errorhandler(Exception)
def unexpected_error(exc):
 app.logger.exception('Request failed')
 return error('ระบบหรือฐานข้อมูลไม่พร้อมใช้งาน กรุณาลองใหม่อีกครั้ง',500)

@app.get('/api/health')
def health():
 connection=connect_db()
 try: execute(connection.cursor(),'SELECT 1').fetchone()
 finally: connection.close()
 return jsonify(status='ok',database='postgresql' if is_postgres() else 'sqlite')

@app.get('/api/products')
def products():
 ensure_daily_plans_applied()
 # The join reaches for the checksum and never the bytes: this response is read
 # on every visit to the sell screen and is what the offline snapshot stores.
 result=rows('SELECT p.id,p.sku,p.barcode,p.name,p.category,p.unit_price,p.cost_price,p.stock_qty,p.stock_min,p.is_active,i.checksum AS image_checksum FROM products p LEFT JOIN product_images i ON i.product_id=p.id WHERE p.store_id=? AND (p.is_active=1 OR p.stock_qty>0) ORDER BY p.category,p.name',(current_store(),))
 return jsonify([{'id':r['id'],'code':r['sku'],'barcode':r['barcode'],'name':r['name'],'category':r['category'],'price':number(r['unit_price']),'cost':number(r['cost_price'] or 0),'stock':r['stock_qty'],'minStock':r['stock_min'],'active':bool(r['is_active']),'icon':CATEGORY_ICONS.get(r['category'],DEFAULT_ICON),'imageUrl':product_image_url(r['id'],r['image_checksum'])} for r in result])

@app.get('/api/products/categories')
def categories(): return jsonify(categories=[r['category'] for r in rows('SELECT DISTINCT category FROM products WHERE store_id=? AND (is_active=1 OR stock_qty>0) ORDER BY category',(current_store(),))])

def product_payload(payload):
 try:
  data={'sku':str(payload.get('code','')).strip(),'name':str(payload.get('name','')).strip(),'category':str(payload.get('category','')).strip(),'price':float(payload.get('price')),'cost':float(payload.get('cost',0) or 0),'stock':int(payload.get('stock',0) or 0),'stock_min':int(payload.get('minStock',0) or 0),'active':1 if payload.get('active',True) else 0}
 except (TypeError,ValueError): return None,'ราคาหรือจำนวนไม่ถูกต้อง'
 if not data['sku'] or not data['name'] or not data['category']: return None,'กรุณากรอกรหัส ชื่อ และหมวดหมู่ให้ครบ'
 if min(data['price'],data['cost'],data['stock'],data['stock_min'])<0: return None,'ค่าตัวเลขต้องไม่ติดลบ'
 return data,None

@app.post('/api/products')
def create_product():
 data,problem=product_payload(request.get_json(silent=True) or {})
 if problem: return error(problem)
 try:
  with transaction() as (_,cursor):
   query='INSERT INTO products (store_id,sku,barcode,name,category,unit_price,cost_price,stock_qty,stock_min,is_active,image_url) VALUES (?,?,\'\',?,?,?,?,?,?,?,\'\')'+(' RETURNING id' if is_postgres() else '')
   result=execute(cursor,query,(current_store(),data['sku'],data['name'],data['category'],data['price'],data['cost'],data['stock'],data['stock_min'],data['active']))
   product_id=result.fetchone()['id'] if is_postgres() else cursor.lastrowid
  return jsonify(id=product_id,code=data['sku'])
 except Exception as exc:
  if 'unique' in str(exc).lower(): return error('รหัสเมนู {} มีอยู่แล้ว'.format(data['sku']))
  raise

@app.put('/api/products/<int:product_id>')
def update_product(product_id):
 data,problem=product_payload(request.get_json(silent=True) or {})
 if problem: return error(problem)
 with transaction() as (_,cursor):
  if not execute(cursor,'SELECT id FROM products WHERE id=? AND store_id=?',(product_id,current_store())).fetchone(): return error('ไม่พบเมนูนี้',404)
  # Stock is left alone on purpose. The form's figure is whatever it read when
  # it opened, so writing it back undid any sale made in between, and left no
  # movement to explain the jump. Stock changes go through /api/stock/adjust.
  execute(cursor,'UPDATE products SET sku=?,name=?,category=?,unit_price=?,cost_price=?,stock_min=?,is_active=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(data['sku'],data['name'],data['category'],data['price'],data['cost'],data['stock_min'],data['active'],product_id))
 return jsonify(id=product_id,code=data['sku'])

@app.patch('/api/products/<int:product_id>/active')
def update_product_active(product_id):
 payload=request.get_json(silent=True) or {}
 if not isinstance(payload.get('active'),bool): return error('สถานะเปิดขายไม่ถูกต้อง')
 with transaction() as (_,cursor):
  if not execute(cursor,'SELECT id FROM products WHERE id=? AND store_id=?',(product_id,current_store())).fetchone(): return error('ไม่พบเมนูนี้',404)
  execute(cursor,'UPDATE products SET is_active=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(1 if payload['active'] else 0,product_id))
 return jsonify(id=product_id,active=payload['active'])

@app.delete('/api/products/<int:product_id>')
def delete_product(product_id):
 with transaction() as (_,cursor):
  if not execute(cursor,'SELECT id FROM products WHERE id=? AND store_id=?',(product_id,current_store())).fetchone(): return error('ไม่พบเมนูนี้',404)
  # A menu with any history -- an order, a stock movement, a prep plan -- is
  # kept so that history still names it, and is only taken off sale. Deleting
  # it anyway broke those references (a 500 on a menu prepared but never sold).
  # Say which happened, so the page does not claim a deletion.
  used=any(execute(cursor,'SELECT 1 FROM {} WHERE product_id=? LIMIT 1'.format(table),(product_id,)).fetchone() for table in ('order_items','stock_movements','stock_plans'))
  if used: execute(cursor,'UPDATE products SET is_active=0,updated_at=CURRENT_TIMESTAMP WHERE id=?',(product_id,))
  else: execute(cursor,'DELETE FROM products WHERE id=?',(product_id,))
 return jsonify(id=product_id,deleted=not used,deactivated=bool(used))

def product_image_url(product_id,checksum):
 """Where a menu picture lives, or None for a menu that has none."""
 return '/api/products/{}/image?v={}'.format(product_id,checksum) if checksum else None

def decode_product_image(raw):
 return decode_uploaded_image(raw,PRODUCT_IMAGE_MAX_BYTES)

def decode_uploaded_image(raw,max_bytes):
 """Validate the data URI a canvas export produces, returning (type,bytes,problem)."""
 if not isinstance(raw,str) or not raw.startswith('data:'): return None,None,'รูปแบบรูปไม่ถูกต้อง'
 header,_,encoded=raw.partition(',')
 if not encoded or ';base64' not in header: return None,None,'รูปแบบรูปไม่ถูกต้อง'
 content_type=header[len('data:'):].split(';')[0].strip().lower()
 if content_type not in PRODUCT_IMAGE_TYPES: return None,None,'รองรับเฉพาะไฟล์ WebP, JPEG และ PNG'
 try: blob=base64.b64decode(encoded,validate=True)
 except ValueError: return None,None,'ไฟล์รูปเสียหาย'
 if not blob: return None,None,'ไฟล์รูปว่างเปล่า'
 if len(blob)>max_bytes: return None,None,'ไฟล์รูปใหญ่เกิน {} KB'.format(max_bytes//1024)
 return content_type,blob,None

def owned_product(cursor,product_id):
 return execute(cursor,'SELECT id FROM products WHERE id=? AND store_id=?',(product_id,current_store())).fetchone()

@app.get('/api/products/<int:product_id>/image')
def product_image(product_id):
 found=rows('SELECT i.content_type,i.checksum,i.data FROM product_images i JOIN products p ON p.id=i.product_id WHERE i.product_id=? AND p.store_id=?',(product_id,current_store()))
 if not found: return error('ไม่พบรูปเมนูนี้',404)
 row=found[0]
 tag='"{}"'.format(row['checksum'])
 if request.headers.get('If-None-Match')==tag: response=app.response_class(status=304)
 else: response=send_file(BytesIO(bytes(row['data'])),mimetype=row['content_type'])
 response.headers['ETag']=tag
 # The address already names these exact bytes, so a picture that changes arrives
 # under a different URL and this copy never has to be revalidated. Private
 # because the menu sits behind the shop's PIN.
 response.headers['Cache-Control']='private, max-age=31536000, immutable'
 return response

@app.put('/api/products/<int:product_id>/image')
def set_product_image(product_id):
 payload=request.get_json(silent=True) or {}
 content_type,blob,problem=decode_product_image(payload.get('image'))
 if problem: return error(problem)
 checksum=hashlib.sha256(blob).hexdigest()[:16]
 with transaction() as (_,cursor):
  if not owned_product(cursor,product_id): return error('ไม่พบเมนูนี้',404)
  execute(cursor,'DELETE FROM product_images WHERE product_id=?',(product_id,))
  execute(cursor,"INSERT INTO product_images (product_id,content_type,byte_size,checksum,data,updated_at) VALUES (?,?,?,?,?,datetime('now'))",(product_id,content_type,len(blob),checksum,blob))
 return jsonify(id=product_id,imageUrl=product_image_url(product_id,checksum),byteSize=len(blob))

@app.delete('/api/products/<int:product_id>/image')
def delete_product_image(product_id):
 with transaction() as (_,cursor):
  if not owned_product(cursor,product_id): return error('ไม่พบเมนูนี้',404)
  execute(cursor,'DELETE FROM product_images WHERE product_id=?',(product_id,))
 return jsonify(id=product_id,imageUrl=None)

@app.post('/api/orders')
def create_order():
 payload=request.get_json(silent=True) or {}; items=payload.get('items') or []; payment=payload.get('paymentMethod','cash'); key=request.headers.get('Idempotency-Key','').strip()
 if not items: return error('ตะกร้าว่างเปล่า')
 if payment not in PAYMENT_METHODS: return error('วิธีชำระเงินไม่ถูกต้อง')
 if not key or len(key)>100: return error('ไม่พบรหัสยืนยันรายการ กรุณาลองใหม่')
 try: discount=float(payload.get('discount',0) or 0)
 except (TypeError,ValueError): return error('ส่วนลดไม่ถูกต้อง')
 if discount<0: return error('ส่วนลดต้องไม่ติดลบ')
 replay,replay_time,business_date=False,None,None
 offline=payload.get('offline') or {}
 if isinstance(offline,dict) and offline.get('businessDate'):
  # A sale already completed on the device: it keeps its own business date and
  # time, otherwise a yesterday sale synced today would land on today's report.
  try: business_date=date.fromisoformat(str(offline.get('businessDate')).strip())
  except (TypeError,ValueError): return error('วันที่ของออเดอร์ออฟไลน์ไม่ถูกต้อง')
  try: replay_time=datetime.fromisoformat(str(offline.get('createdAt','')).strip().replace('Z','+00:00'))
  except (TypeError,ValueError): return error('เวลาของออเดอร์ออฟไลน์ไม่ถูกต้อง')
  if replay_time.tzinfo is None: replay_time=replay_time.replace(tzinfo=timezone.utc)
  replay_time=replay_time.astimezone(BANGKOK_TZ)
  now=datetime.now(BANGKOK_TZ)
  if business_date>now.date() or replay_time>now: return error('ออเดอร์ออฟไลน์ระบุเวลาในอนาคต')
  replay=True
 store=current_store()
 with transaction() as (_,cursor):
  if is_postgres():
   execute(cursor,'SELECT pg_advisory_xact_lock(hashtext(?))',(key,))
  duplicate=execute(cursor,'SELECT order_number,subtotal,discount,vat,total,payment_method FROM orders WHERE idempotency_key=?',(key,)).fetchone()
  if duplicate: return jsonify(orderNumber=duplicate['order_number'],subtotal=number(duplicate['subtotal']),discount=number(duplicate['discount']),vat=number(duplicate['vat']),total=number(duplicate['total']),paymentMethod=duplicate['payment_method'],duplicate=True)
  lines=[]; shortfalls=[]; subtotal=0.0; lock=' FOR UPDATE' if is_postgres() else ''
  for item in items:
   product=execute(cursor,'SELECT id,sku,name,unit_price,stock_qty FROM products WHERE id=? AND store_id=? AND (is_active=1 OR stock_qty>0)'+lock,(item.get('productId'),store)).fetchone()
   try:
    qty=int(item.get('qty',0)); giveaway_qty=int(item.get('giveawayQty',0) or 0)
   except (TypeError,ValueError): qty=0
   if not product or qty<=0 or giveaway_qty<0 or giveaway_qty>qty: return error('สินค้าในตะกร้าหรือจำนวนแถมไม่ถูกต้อง')
   # A replayed sale was already paid for, so it is recorded even when another
   # device sold the stock first; the shortfall is flagged for a human instead.
   if qty>product['stock_qty'] and not replay: return error('{} คงเหลือไม่พอ (เหลือ {} ชิ้น)'.format(product['name'],product['stock_qty']))
   if qty>product['stock_qty']: shortfalls.append({'productId':product['id'],'productName':product['name'],'shortfall':qty-product['stock_qty']})
   paid_qty=qty-giveaway_qty; line_total=paid_qty*float(product['unit_price']); subtotal+=line_total; lines.append((product,qty,giveaway_qty,paid_qty,line_total))
  if discount>subtotal: return error('ส่วนลดมากกว่ายอดรวม')
  total=subtotal-discount
  order_time=replay_time if replay else datetime.now(BANGKOK_TZ)
  today=business_date.isoformat() if replay else order_time.date().isoformat()
  order_base=order_time.strftime('%Y%m%d%H%M')
  if is_postgres(): execute(cursor,'SELECT pg_advisory_xact_lock(hashtext(?))',('order-number:'+order_base,))
  same_minute=execute(cursor,'SELECT COUNT(*) total FROM orders WHERE store_id=? AND (order_number=? OR order_number LIKE ?)',(store,order_base,order_base+'-%')).fetchone()['total']
  order_number=order_base if same_minute==0 else '{}-{:02d}'.format(order_base,same_minute+1)
  customer=execute(cursor,'SELECT id FROM customers WHERE customer_type=? AND is_active=1 LIMIT 1',(payload.get('customerType','walkin'),)).fetchone()
  note=payload.get('note')
  if shortfalls:
   detail=', '.join('{} ขาด {} ชิ้น'.format(item['productName'],item['shortfall']) for item in shortfalls)
   note=' | '.join([part for part in (note,STOCK_REVIEW_NOTE+' '+detail) if part])
  query='INSERT INTO orders (store_id,order_number,idempotency_key,order_date,customer_id,payment_method,subtotal,discount,vat,total,status,note) VALUES (?,?,?,?,?,?,?,?,0,?,\'completed\',?)'+(' RETURNING id' if is_postgres() else '')
  result=execute(cursor,query,(store,order_number,key,today,customer['id'] if customer else None,payment,subtotal,discount,total,note))
  order_id=result.fetchone()['id'] if is_postgres() else cursor.lastrowid
  for product,qty,giveaway_qty,paid_qty,line_total in lines:
   execute(cursor,'INSERT INTO order_items (order_id,product_id,product_name,sku,quantity,giveaway_qty,unit_price,discount,line_total) VALUES (?,?,?,?,?,?,?,0,?)',(order_id,product['id'],product['name'],product['sku'],qty,giveaway_qty,product['unit_price'],line_total))
   if replay:
    # stock_qty carries CHECK (stock_qty >= 0) on both engines, so a replayed
    # oversell floors at zero and the difference is reported in the order note.
    floor='GREATEST(stock_qty-?,0)' if is_postgres() else 'MAX(stock_qty-?,0)'
    execute(cursor,'UPDATE products SET stock_qty='+floor+',updated_at=CURRENT_TIMESTAMP WHERE id=?',(qty,product['id']))
   else:
    updated=execute(cursor,'UPDATE products SET stock_qty=stock_qty-?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND stock_qty>=?',(qty,product['id'],qty))
    if updated.rowcount!=1: raise ValueError('สต็อกเปลี่ยนแปลง กรุณาลองใหม่')
   if paid_qty:
    execute(cursor,'INSERT INTO stock_movements (store_id,product_id,movement_type,quantity,reference_type,reference_id,note) VALUES (?,?,\'sale\',?,\'order\',?,NULL)',(store,product['id'],-paid_qty,order_number))
   if giveaway_qty:
    execute(cursor,"INSERT INTO stock_movements (store_id,product_id,movement_type,quantity,reference_type,reference_id,note) VALUES (?,?,'stock_out',?,'giveaway',?,'แถมในออเดอร์')",(store,product['id'],-giveaway_qty,order_number))
  execute(cursor,'INSERT INTO payments (order_id,payment_method,paid_amount,change_amount,payment_reference) VALUES (?,?,?,0,?)',(order_id,payment,total,order_number))
  for promotion_id,quantity,amount in order_promotions(cursor,store,payload.get('promotions'),discount):
   execute(cursor,'INSERT INTO order_promotions (order_id,promotion_id,quantity,discount) VALUES (?,?,?,?)',(order_id,promotion_id,quantity,amount))
 return jsonify(orderNumber=order_number,subtotal=subtotal,discount=discount,vat=0,total=total,paymentMethod=payment,stockReview=bool(shortfalls),stockShortfalls=shortfalls)

@app.post('/api/orders/<int:order_id>/cancel')
def cancel_order(order_id):
 with transaction() as (_,cursor):
  order=execute(cursor,'SELECT id,status,order_number FROM orders WHERE id=? AND store_id=?',(order_id,current_store())).fetchone()
  if not order: return error('ไม่พบออเดอร์นี้',404)
  if order['status']!='completed': return error('ออเดอร์นี้ถูกยกเลิกไปแล้ว')
  items=execute(cursor,'SELECT product_id,quantity,giveaway_qty FROM order_items WHERE order_id=?',(order_id,)).fetchall()
  for item in items:
   execute(cursor,'UPDATE products SET stock_qty=stock_qty+?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(item['quantity'],item['product_id']))
   paid_qty=item['quantity']-item['giveaway_qty']
   if paid_qty:
    execute(cursor,"INSERT INTO stock_movements (store_id,product_id,movement_type,quantity,reference_type,reference_id,note) VALUES (?,?,'sale',?,'order',?,'ยกเลิกออเดอร์')",(current_store(),item['product_id'],paid_qty,order['order_number']))
   if item['giveaway_qty']:
    execute(cursor,"INSERT INTO stock_movements (store_id,product_id,movement_type,quantity,reference_type,reference_id,note) VALUES (?,?,'stock_out',?,'giveaway',?,'ยกเลิกออเดอร์')",(current_store(),item['product_id'],item['giveaway_qty'],order['order_number']))
  execute(cursor,"UPDATE orders SET status='cancelled' WHERE id=?",(order_id,))
 return jsonify(id=order_id,cancelled=True)

@app.get('/api/orders')
def list_orders():
 report_date=request.args.get('date') or bangkok_today().isoformat()
 if report_date>bangkok_today().isoformat(): return error('เลือกวันที่ไม่เกินวันนี้')
 store=current_store(); connection=connect_db()
 try:
  cursor=connection.cursor()
  order_rows=execute(cursor,'SELECT id,order_number,created_at,payment_method,subtotal,discount,total,status FROM orders WHERE store_id=? AND order_date=? ORDER BY created_at',(store,report_date)).fetchall()
  item_rows=execute(cursor,'SELECT oi.order_id,oi.product_name,oi.sku,oi.quantity,oi.giveaway_qty,oi.unit_price,oi.line_total FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE o.store_id=? AND o.order_date=? ORDER BY oi.id',(store,report_date)).fetchall()
 finally: connection.close()
 grouped={}
 for r in item_rows: grouped.setdefault(r['order_id'],[]).append({'name':r['product_name'],'code':r['sku'],'qty':r['quantity'],'giveawayQty':r['giveaway_qty'],'unitPrice':number(r['unit_price']),'lineTotal':number(r['line_total'])})
 orders=[{'id':r['id'],'orderNumber':r['order_number'],'time':local_timestamp(r['created_at']),'paymentMethod':r['payment_method'],'subtotal':number(r['subtotal']),'discount':number(r['discount']),'total':number(r['total']),'status':r['status'],'items':grouped.get(r['id'],[])} for r in order_rows]
 return jsonify(date=report_date,orders=orders)

@app.post('/api/stock/adjust')
def adjust_stock():
 payload=request.get_json(silent=True) or {}; reason=payload.get('reason')
 if reason not in STOCK_REASONS: return error('ประเภทการปรับสต็อกไม่ถูกต้อง')
 try: quantity=int(payload.get('quantity',0))
 except (TypeError,ValueError): return error('จำนวนไม่ถูกต้อง')
 if not quantity: return error('จำนวนต้องไม่เป็นศูนย์')
 movement,reference,sign,default_note=STOCK_REASONS[reason]; delta=quantity if sign is None else sign*abs(quantity)
 with transaction() as (_,cursor):
  product=execute(cursor,'SELECT id,name,stock_qty FROM products WHERE id=? AND store_id=?'+(' FOR UPDATE' if is_postgres() else ''),(payload.get('productId'),current_store())).fetchone()
  if not product: return error('ไม่พบสินค้า',404)
  if reason.startswith('undo_'):
   day_start,day_end=local_day_bounds(bangkok_today().isoformat())
  if reason=='undo_prepare':
   prepared=execute(cursor,"SELECT COALESCE(SUM(quantity),0) total FROM stock_movements WHERE store_id=? AND product_id=? AND reference_type='daily_prep' AND created_at>=? AND created_at<?",(current_store(),product['id'],day_start,day_end)).fetchone()['total']
   if prepared<abs(quantity): return error('ไม่มียอดเตรียมของวันนี้ให้ยกเลิก')
  if reason in {'undo_giveaway','undo_waste'}:
   reference_type='giveaway' if reason=='undo_giveaway' else 'waste'
   movement_total=execute(cursor,"SELECT COALESCE(SUM(quantity),0) total FROM stock_movements WHERE store_id=? AND product_id=? AND reference_type=? AND created_at>=? AND created_at<?",(current_store(),product['id'],reference_type,day_start,day_end)).fetchone()['total']
   if -movement_total<abs(quantity): return error('ไม่มีรายการของวันนี้ให้ยกเลิก')
  new_stock=product['stock_qty']+delta
  if new_stock<0: return error('{} มีสต็อกไม่พอ (เหลือ {} ชิ้น)'.format(product['name'],product['stock_qty']))
  execute(cursor,'UPDATE products SET stock_qty=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(new_stock,product['id']))
  execute(cursor,'INSERT INTO stock_movements (store_id,product_id,movement_type,quantity,reference_type,reference_id,note) VALUES (?,?,?,?,?,NULL,?)',(current_store(),product['id'],movement,delta,reference,payload.get('note') or default_note))
 return jsonify(productId=product['id'],stock=new_stock)

@app.post('/api/stock/historical-correction')
def historical_stock_correction():
 payload=request.get_json(silent=True) or {}; raw_target=payload.get('targetStock'); raw_date=str(payload.get('date',''))
 try: report_date=date.fromisoformat(raw_date); target_stock=int(raw_target)
 except (TypeError,ValueError): return error('วันที่หรือยอดสต็อกไม่ถูกต้อง')
 if report_date.isoformat()!=raw_date or report_date>bangkok_today(): return error('เลือกวันที่ไม่เกินวันนี้')
 if isinstance(raw_target,bool) or target_stock<0 or str(target_stock)!=str(raw_target): return error('ยอดสต็อกต้องเป็นจำนวนเต็มตั้งแต่ 0 ขึ้นไป')
 _,day_end=local_day_bounds(raw_date)
 effective_at=day_end-timedelta(seconds=1) if is_postgres() else (datetime.strptime(day_end,'%Y-%m-%d %H:%M:%S')-timedelta(seconds=1)).strftime('%Y-%m-%d %H:%M:%S')
 with transaction() as (_,cursor):
  product=execute(cursor,'SELECT id,name,stock_qty FROM products WHERE id=? AND store_id=?'+(' FOR UPDATE' if is_postgres() else ''),(payload.get('productId'),current_store())).fetchone()
  if not product: return error('ไม่พบสินค้า',404)
  future=execute(cursor,'SELECT COALESCE(SUM(quantity),0) total FROM stock_movements WHERE store_id=? AND product_id=? AND created_at>=?',(current_store(),product['id'],day_end)).fetchone()['total']
  historical_stock=product['stock_qty']-future; delta=target_stock-historical_stock; new_current=product['stock_qty']+delta
  if new_current<0: return error('การปรับย้อนหลังทำให้สต็อกปัจจุบันติดลบ')
  if delta:
   execute(cursor,'UPDATE products SET stock_qty=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(new_current,product['id']))
   execute(cursor,"INSERT INTO stock_movements (store_id,product_id,movement_type,quantity,reference_type,reference_id,note,created_at) VALUES (?,?,'adjust',?,'correction',NULL,?,?)",(current_store(),product['id'],delta,str(payload.get('note','')).strip() or 'ปรับยอดย้อนหลัง',effective_at))
 return jsonify(productId=product['id'],date=raw_date,previousStock=historical_stock,targetStock=target_stock,delta=delta,currentStock=new_current,noChange=delta==0)

@app.post('/api/stock/reconcile')
def reconcile_stock():
 """Correct current stock after an offline sync oversold it.

 Only products and stock_movements are touched: orders, their movements, revenue,
 giveaway and waste totals all stay exactly as they were recorded.
 """
 payload=request.get_json(silent=True) or {}; raw_verified=payload.get('verifiedStock')
 if isinstance(raw_verified,bool): return error(VERIFIED_STOCK_ERROR)
 try: verified_stock=int(raw_verified)
 except (TypeError,ValueError): return error(VERIFIED_STOCK_ERROR)
 # Rejecting a value that does not round-trip keeps 5.5 and '5abc' out.
 if verified_stock<0 or str(verified_stock)!=str(raw_verified).strip(): return error(VERIFIED_STOCK_ERROR)
 reconciliation_id=str(payload.get('reconciliationId') or '').strip()[:100] or None
 with transaction() as (_,cursor):
  product=execute(cursor,'SELECT id,name,stock_qty FROM products WHERE id=? AND store_id=?'+(' FOR UPDATE' if is_postgres() else ''),(payload.get('productId'),current_store())).fetchone()
  if not product: return error('ไม่พบสินค้า',404)
  previous_stock=product['stock_qty']; delta=verified_stock-previous_stock
  if delta:
   # quantity carries CHECK (quantity != 0), so an unchanged count records no
   # movement — the reconciliation is simply a no-op.
   execute(cursor,'UPDATE products SET stock_qty=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(verified_stock,product['id']))
   note='{} {} → {}'.format(STOCK_RECONCILIATION_NOTE,previous_stock,verified_stock)
   supplied=str(payload.get('note','')).strip()
   if supplied: note=note+' | '+supplied
   execute(cursor,"INSERT INTO stock_movements (store_id,product_id,movement_type,quantity,reference_type,reference_id,note) VALUES (?,?,'adjust',?,?,?,?)",(current_store(),product['id'],delta,STOCK_RECONCILIATION_REASON,reconciliation_id,note))
 return jsonify(productId=product['id'],productName=product['name'],previousStock=previous_stock,verifiedStock=verified_stock,delta=delta,currentStock=verified_stock,noChange=delta==0,reason=STOCK_RECONCILIATION_REASON)

@app.get('/api/reports/daily-summary')
def daily_summary():
 report_date=request.args.get('date') or bangkok_today().isoformat()
 result=rows('SELECT payment_method,COUNT(*) order_count,COALESCE(SUM(total),0) amount FROM orders WHERE store_id=? AND order_date=? AND status=\'completed\' GROUP BY payment_method',(current_store(),report_date))
 cash=sum(number(r['amount']) for r in result if r['payment_method']=='cash'); transfer=sum(number(r['amount']) for r in result if r['payment_method']!='cash')
 return jsonify(date=report_date,orderCount=sum(r['order_count'] for r in result),cashTotal=cash,transferTotal=transfer,totalRevenue=cash+transfer)

@app.get('/api/reports/days')
def report_days():
 order_days=rows("SELECT order_date,COUNT(*) order_count,COALESCE(SUM(total),0) total_revenue FROM orders WHERE store_id=? AND status='completed' GROUP BY order_date ORDER BY order_date DESC",(current_store(),))
 closure_days=rows('SELECT report_date,closed_at FROM daily_closures WHERE store_id=? ORDER BY report_date DESC',(current_store(),))
 days={iso_date(r['order_date']):{'date':iso_date(r['order_date']),'orderCount':r['order_count'],'totalRevenue':number(r['total_revenue']),'closedAt':None} for r in order_days}
 for closure in closure_days:
  closure_date=iso_date(closure['report_date'])
  item=days.setdefault(closure_date,{'date':closure_date,'orderCount':0,'totalRevenue':0,'closedAt':None})
  item['closedAt']=local_timestamp(closure['closed_at'])
 for item in days.values():
  menu_items=stock_data(current_store(),item['date'])
  item['soldQty']=sum(menu['sold'] for menu in menu_items)
  item['giveawayQty']=sum(menu['giveaway'] for menu in menu_items)
  item['remainingQty']=sum(menu['stockNow'] for menu in menu_items if menu['active'])
 return jsonify(days=sorted(days.values(),key=lambda item:item['date'],reverse=True))

@app.post('/api/reports/close-day')
def mark_day_closed():
 report_date=bangkok_today().isoformat()
 with transaction() as (_,cursor):
  store=current_store()
  existing=execute(cursor,'SELECT report_date FROM daily_closures WHERE store_id=? AND report_date=?',(store,report_date)).fetchone()
  if existing: execute(cursor,'UPDATE daily_closures SET closed_at=CURRENT_TIMESTAMP WHERE store_id=? AND report_date=?',(store,report_date))
  else: execute(cursor,'INSERT INTO daily_closures (store_id,report_date) VALUES (?,?)',(store,report_date))
  closed=execute(cursor,'SELECT closed_at FROM daily_closures WHERE store_id=? AND report_date=?',(store,report_date)).fetchone()
 return jsonify(date=report_date,closedAt=local_timestamp(closed['closed_at']))

ANALYTICS_MAX_DAYS=366

@app.get('/api/analytics')
def analytics():
 raw_start=request.args.get('start'); raw_end=request.args.get('end')
 if raw_start is not None or raw_end is not None:
  try: start_date=date.fromisoformat(str(raw_start)); end_date=date.fromisoformat(str(raw_end))
  except ValueError: return error('วันที่ไม่ถูกต้อง')
  if start_date.isoformat()!=raw_start or end_date.isoformat()!=raw_end: return error('วันที่ไม่ถูกต้อง')
  if start_date>end_date: return error('วันเริ่มต้องไม่เกินวันสิ้นสุด')
  if end_date>bangkok_today(): return error('เลือกวันที่ไม่เกินวันนี้')
  days=(end_date-start_date).days+1
  if days>ANALYTICS_MAX_DAYS: return error('เลือกช่วงได้ไม่เกิน {} วัน'.format(ANALYTICS_MAX_DAYS))
 else:
  try: days=int(request.args.get('days','7'))
  except (TypeError,ValueError): return error('ช่วงเวลาไม่ถูกต้อง')
  if days not in {1,7,30}: return error('รองรับช่วงเวลา 1, 7 หรือ 30 วัน')
  end_date=bangkok_today(); start_date=end_date-timedelta(days=days-1)
 start_iso=start_date.isoformat(); end_iso=end_date.isoformat()
 movement_start,_=local_day_bounds(start_iso); _,movement_end=local_day_bounds(end_iso)
 store=current_store(); connection=connect_db()
 try:
  cursor=connection.cursor()
  order_summary=execute(cursor,"SELECT COUNT(*) order_count,COALESCE(SUM(total),0) revenue,COALESCE(SUM(discount),0) discount FROM orders WHERE store_id=? AND order_date>=? AND order_date<=? AND status='completed'",(store,start_iso,end_iso)).fetchone()
  cost_row=execute(cursor,"SELECT COALESCE(SUM(oi.quantity*p.cost_price),0) cost_total FROM order_items oi JOIN orders o ON o.id=oi.order_id JOIN products p ON p.id=oi.product_id WHERE o.store_id=? AND o.order_date>=? AND o.order_date<=? AND o.status='completed'",(store,start_iso,end_iso)).fetchone()
  daily_rows=execute(cursor,"SELECT order_date,COUNT(*) order_count,COALESCE(SUM(total),0) revenue FROM orders WHERE store_id=? AND order_date>=? AND order_date<=? AND status='completed' GROUP BY order_date ORDER BY order_date",(store,start_iso,end_iso)).fetchall()
  top_rows=execute(cursor,"SELECT oi.product_id,oi.product_name,oi.sku,SUM(oi.quantity-oi.giveaway_qty) sold_qty,COALESCE(SUM(oi.line_total),0) revenue FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE o.store_id=? AND o.order_date>=? AND o.order_date<=? AND o.status='completed' GROUP BY oi.product_id,oi.product_name,oi.sku HAVING SUM(oi.quantity-oi.giveaway_qty)>0 ORDER BY sold_qty DESC,revenue DESC LIMIT 5",(store,start_iso,end_iso)).fetchall()
  loss_rows=execute(cursor,"SELECT p.id,p.name,p.sku,COALESCE(SUM(CASE WHEN sm.reference_type='giveaway' THEN -sm.quantity ELSE 0 END),0) giveaway_qty,COALESCE(SUM(CASE WHEN sm.reference_type='waste' THEN -sm.quantity ELSE 0 END),0) waste_qty FROM stock_movements sm JOIN products p ON p.id=sm.product_id WHERE sm.store_id=? AND sm.created_at>=? AND sm.created_at<? AND sm.reference_type IN ('giveaway','waste') GROUP BY p.id,p.name,p.sku HAVING COALESCE(SUM(CASE WHEN sm.reference_type IN ('giveaway','waste') THEN -sm.quantity ELSE 0 END),0)>0 ORDER BY (COALESCE(SUM(CASE WHEN sm.reference_type='giveaway' THEN -sm.quantity ELSE 0 END),0)+COALESCE(SUM(CASE WHEN sm.reference_type='waste' THEN -sm.quantity ELSE 0 END),0)) DESC LIMIT 5",(store,movement_start,movement_end)).fetchall()
  low_rows=execute(cursor,'SELECT id,name,sku,stock_qty,stock_min FROM products WHERE store_id=? AND is_active=1 AND stock_qty<=stock_min ORDER BY stock_qty,stock_min DESC,name LIMIT 8',(current_store(),)).fetchall()
 finally: connection.close()
 daily_map={iso_date(r['order_date']):r for r in daily_rows}
 daily=[]
 for offset in range(days):
  day=(start_date+timedelta(days=offset)).isoformat(); row=daily_map.get(day)
  daily.append({'date':day,'orderCount':row['order_count'] if row else 0,'revenue':number(row['revenue']) if row else 0})
 revenue=number(order_summary['revenue']); order_count=order_summary['order_count']; cost_total=number(cost_row['cost_total'])
 return jsonify(
  startDate=start_iso,endDate=end_iso,
  overview={'revenue':revenue,'orderCount':order_count,'averageTicket':round(revenue/order_count,2) if order_count else 0,'discount':number(order_summary['discount']),'cost':cost_total,'grossProfit':revenue-cost_total},
  daily=daily,
  topProducts=[{'productId':r['product_id'],'name':r['product_name'],'code':r['sku'],'soldQty':r['sold_qty'],'revenue':number(r['revenue'])} for r in top_rows],
  losses=[{'productId':r['id'],'name':r['name'],'code':r['sku'],'giveawayQty':r['giveaway_qty'],'wasteQty':r['waste_qty']} for r in loss_rows],
  lowStock=[{'productId':r['id'],'name':r['name'],'code':r['sku'],'stock':r['stock_qty'],'minStock':r['stock_min']} for r in low_rows]
 )

def stock_data(store,report_date):
 connection=connect_db()
 try:
  cursor=connection.cursor()
  result=execute(cursor,'SELECT p.id,p.sku,p.name,p.category,p.unit_price,p.cost_price,p.stock_qty,p.stock_min,p.is_active,i.checksum AS image_checksum FROM products p LEFT JOIN product_images i ON i.product_id=p.id WHERE p.store_id=? ORDER BY p.category,p.name',(store,)).fetchall(); movements=movement_summary(connection,store,report_date)
  _,day_end=local_day_bounds(report_date)
  future_rows=execute(cursor,'SELECT product_id,COALESCE(SUM(quantity),0) total_qty FROM stock_movements WHERE store_id=? AND created_at>=? GROUP BY product_id',(store,day_end)).fetchall()
  future_movements={row['product_id']:row['total_qty'] for row in future_rows}
 finally: connection.close()
 items=[]
 for p in result:
  m=movements.get(p['id'],{'prepared':0,'sold':0,'giveaway':0,'waste':0}); prepared=m['prepared']
  stock_at_day_end=p['stock_qty']-future_movements.get(p['id'],0)
  items.append({'productId':p['id'],'code':p['sku'],'name':p['name'],'category':p['category'],'icon':CATEGORY_ICONS.get(p['category'],DEFAULT_ICON),'imageUrl':product_image_url(p['id'],p['image_checksum']),'active':bool(p['is_active']),'price':number(p['unit_price']),'cost':number(p['cost_price'] or 0),'minStock':p['stock_min'],'stockNow':stock_at_day_end,**m,'sellThrough':round(m['sold']/prepared,4) if prepared else None})
 return items

@app.get('/api/stock/daily-summary')
def stock_summary():
 ensure_daily_plans_applied()
 report_date=request.args.get('date') or bangkok_today().isoformat()
 try:
  selected_date=date.fromisoformat(report_date)
 except ValueError:
  return error('รูปแบบวันที่ไม่ถูกต้อง')
 if selected_date>bangkok_today(): return error('ไม่สามารถดูข้อมูลของวันข้างหน้าได้')
 return jsonify(date=report_date,items=stock_data(current_store(),report_date))

@app.get('/api/stock/plans')
def stock_plans():
 result=rows("SELECT sp.id,sp.product_id,sp.plan_date,sp.quantity,p.name,p.sku FROM stock_plans sp JOIN products p ON p.id=sp.product_id WHERE sp.store_id=? AND sp.status='pending' ORDER BY sp.plan_date,p.name",(current_store(),))
 return jsonify([{'id':r['id'],'productId':r['product_id'],'date':iso_date(r['plan_date']),'quantity':r['quantity'],'name':r['name'],'code':r['sku']} for r in result])

@app.post('/api/stock/plans')
def create_stock_plan():
 payload=request.get_json(silent=True) or {}
 try: quantity=int(payload.get('quantity',0))
 except (TypeError,ValueError): return error('จำนวนไม่ถูกต้อง')
 if quantity<=0: return error('จำนวนต้องมากกว่า 0')
 plan_date=str(payload.get('date','')).strip()
 today=bangkok_today().isoformat()
 if not plan_date or plan_date<today: return error('เลือกวันที่ตั้งแต่วันนี้เป็นต้นไป')
 with transaction() as (_,cursor):
  product=execute(cursor,'SELECT id FROM products WHERE id=? AND store_id=?',(payload.get('productId'),current_store())).fetchone()
  if not product: return error('ไม่พบสินค้า',404)
  query='INSERT INTO stock_plans (store_id,product_id,plan_date,quantity,note) VALUES (?,?,?,?,?)'+(' RETURNING id' if is_postgres() else '')
  result=execute(cursor,query,(current_store(),product['id'],plan_date,quantity,payload.get('note')))
  plan_id=result.fetchone()['id'] if is_postgres() else cursor.lastrowid
  apply_due_stock_plans(cursor,current_store(),today)
 return jsonify(id=plan_id)

@app.delete('/api/stock/plans/<int:plan_id>')
def cancel_stock_plan(plan_id):
 with transaction() as (_,cursor):
  plan=execute(cursor,'SELECT status FROM stock_plans WHERE id=? AND store_id=?',(plan_id,current_store())).fetchone()
  if not plan: return error('ไม่พบแผนนี้',404)
  if plan['status']!='pending': return error('แผนนี้ถูกเติมสต็อกไปแล้ว ยกเลิกไม่ได้')
  execute(cursor,"UPDATE stock_plans SET status='cancelled' WHERE id=?",(plan_id,))
 return jsonify(id=plan_id,cancelled=True)

# Promotions the shop sets up for itself. The till works out the discount, online
# or off, so these endpoints only keep the list. The limits are mirrored in
# frontend/src/domain/promotionForm.ts.
PROMOTION_KINDS={'price','bundle'}
PROMOTION_NAME_MAX=60
PROMOTION_BUNDLE_MAX=20
PROMOTION_PRICE_MAX=Decimal('1000000')
PROMOTION_TIME=re.compile(r'([01]\d|2[0-3]):[0-5]\d')

def promotion_payload(payload):
 """Read a promotion form. Returns (data or None, error message or None)."""
 name=str(payload.get('name') or '').strip()
 if not name: return None,'กรุณาตั้งชื่อโปร'
 if len(name)>PROMOTION_NAME_MAX: return None,'ชื่อโปรยาวเกิน {} ตัวอักษร'.format(PROMOTION_NAME_MAX)
 kind=payload.get('kind')
 if kind not in PROMOTION_KINDS: return None,'ประเภทโปรไม่ถูกต้อง'
 product_ids=payload.get('productIds')
 if not isinstance(product_ids,list) or not product_ids: return None,'เลือกเมนูอย่างน้อย 1 เมนู'
 if any(isinstance(value,bool) or not isinstance(value,int) for value in product_ids): return None,'เมนูที่เลือกไม่ถูกต้อง'
 raw_price=payload.get('price')
 try: price=Decimal(str(raw_price)) if not isinstance(raw_price,bool) else None
 except Exception: price=None
 if price is None or not price.is_finite() or price>PROMOTION_PRICE_MAX: return None,'ราคาโปรไม่ถูกต้อง'
 price=price.quantize(Decimal('0.01'))
 if price<=0: return None,'ราคาโปรต้องมากกว่า 0'
 quantity=1
 if kind=='bundle':
  quantity=payload.get('quantity')
  if isinstance(quantity,bool) or not isinstance(quantity,int) or not 2<=quantity<=PROMOTION_BUNDLE_MAX: return None,'จำนวนชิ้นต้องอยู่ระหว่าง 2 ถึง {}'.format(PROMOTION_BUNDLE_MAX)
 times=[]
 for field in ('startTime','endTime'):
  value=payload.get(field) or None
  if value is not None and (not isinstance(value,str) or not PROMOTION_TIME.fullmatch(value)): return None,'เวลาของโปรไม่ถูกต้อง'
  times.append(value)
 if times[0] and times[1] and times[0]>=times[1]: return None,'เวลาเริ่มต้องมาก่อนเวลาสิ้นสุด'
 if not isinstance(payload.get('oneDay'),bool): return None,'ระยะเวลาของโปรไม่ถูกต้อง'
 return {'name':name,'kind':kind,'product_ids':sorted(set(product_ids)),'quantity':quantity,'price':number(price),'one_day':1 if payload['oneDay'] else 0,'start_time':times[0],'end_time':times[1]},None

def promotion_is_on(row):
 """Switched on, and not a one-day promotion left over from another day."""
 return bool(row['is_active']) and (not row['one_day'] or (row['activated_on'] is not None and iso_date(row['activated_on'])==bangkok_today().isoformat()))

def promotion_rows(cursor,store,promotion_id=None):
 one=' AND p.id=?' if promotion_id is not None else ''; params=(store,) if promotion_id is None else (store,promotion_id)
 found=execute(cursor,'SELECT p.id,p.name,p.kind,p.quantity,p.price,p.one_day,p.activated_on,p.start_time,p.end_time,p.is_active FROM promotions p WHERE p.store_id=? AND p.is_deleted=0'+one+' ORDER BY p.id DESC',params).fetchall()
 links=execute(cursor,'SELECT pp.promotion_id,pp.product_id FROM promotion_products pp JOIN promotions p ON p.id=pp.promotion_id WHERE p.store_id=? AND p.is_deleted=0'+one+' ORDER BY pp.product_id',params).fetchall()
 used=execute(cursor,"SELECT op.promotion_id,SUM(op.quantity) quantity,SUM(op.discount) discount FROM order_promotions op JOIN promotions p ON p.id=op.promotion_id JOIN orders o ON o.id=op.order_id WHERE p.store_id=? AND p.is_deleted=0"+one+" AND o.status='completed' GROUP BY op.promotion_id",params).fetchall()
 products={}
 for link in links: products.setdefault(link['promotion_id'],[]).append(link['product_id'])
 totals={row['promotion_id']:row for row in used}
 result=[]
 for row in found:
  total=totals.get(row['id']); on=promotion_is_on(row)
  result.append({'id':row['id'],'name':row['name'],'kind':row['kind'],'productIds':products.get(row['id'],[]),'quantity':row['quantity'],'price':number(row['price']),'oneDay':bool(row['one_day']),'activeOn':iso_date(row['activated_on']) if on and row['one_day'] else None,'startTime':row['start_time'],'endTime':row['end_time'],'active':on,'soldQty':total['quantity'] if total else 0,'discountTotal':number(total['discount']) if total else 0})
 return result

def owned_promotion(cursor,promotion_id):
 return execute(cursor,'SELECT id,one_day,activated_on,is_active FROM promotions WHERE id=? AND store_id=? AND is_deleted=0',(promotion_id,current_store())).fetchone()

def link_promotion_products(cursor,promotion_id,product_ids):
 execute(cursor,'DELETE FROM promotion_products WHERE promotion_id=?',(promotion_id,))
 for product_id in product_ids: execute(cursor,'INSERT INTO promotion_products (promotion_id,product_id) VALUES (?,?)',(promotion_id,product_id))

def unknown_products(cursor,product_ids):
 known={row['id'] for row in execute(cursor,'SELECT id FROM products WHERE store_id=?',(current_store(),)).fetchall()}
 return [product_id for product_id in product_ids if product_id not in known]

def order_promotions(cursor,store,raw,discount):
 """Which promotions made up an order's discount, as (id, pieces, baht) rows.

 Only the report reads these, so anything that does not add up is left out
 rather than refused: a sale that was already paid for must still be recorded.
 """
 found={}
 for entry in raw if isinstance(raw,list) else []:
  if not isinstance(entry,dict): continue
  promotion_id,quantity,amount=entry.get('promotionId'),entry.get('quantity'),entry.get('discount')
  if any(isinstance(value,bool) for value in (promotion_id,quantity,amount)): continue
  if not isinstance(promotion_id,int) or not 0<promotion_id<2**31 or promotion_id in found: continue
  if not isinstance(quantity,int) or not 0<quantity<2**31: continue
  if not isinstance(amount,(int,float)) or not 0<=amount<=1e9: continue
  if not execute(cursor,'SELECT id FROM promotions WHERE id=? AND store_id=?',(promotion_id,store)).fetchone(): continue
  found[promotion_id]=(promotion_id,quantity,round(float(amount),2))
 if sum(row[2] for row in found.values())>discount+0.005: return []
 return list(found.values())

@app.get('/api/promotions')
def list_promotions():
 connection=connect_db()
 try: found=promotion_rows(connection.cursor(),current_store())
 finally: connection.close()
 return jsonify(storeId=current_store(),promotions=found)

@app.post('/api/promotions')
def create_promotion():
 payload=request.get_json(silent=True) or {}
 data,problem=promotion_payload(payload)
 if problem: return error(problem)
 if not isinstance(payload.get('active',False),bool): return error('สถานะโปรไม่ถูกต้อง')
 active=payload.get('active',False); store=current_store()
 with transaction() as (_,cursor):
  if unknown_products(cursor,data['product_ids']): return error('ไม่พบเมนูที่เลือก',404)
  query='INSERT INTO promotions (store_id,name,kind,quantity,price,one_day,activated_on,start_time,end_time,is_active) VALUES (?,?,?,?,?,?,?,?,?,?)'+(' RETURNING id' if is_postgres() else '')
  result=execute(cursor,query,(store,data['name'],data['kind'],data['quantity'],data['price'],data['one_day'],bangkok_today().isoformat() if active else None,data['start_time'],data['end_time'],1 if active else 0))
  promotion_id=result.fetchone()['id'] if is_postgres() else cursor.lastrowid
  link_promotion_products(cursor,promotion_id,data['product_ids'])
  saved=promotion_rows(cursor,store,promotion_id)[0]
 return jsonify(saved)

@app.put('/api/promotions/<int:promotion_id>')
def update_promotion(promotion_id):
 data,problem=promotion_payload(request.get_json(silent=True) or {})
 if problem: return error(problem)
 with transaction() as (_,cursor):
  existing=owned_promotion(cursor,promotion_id)
  if not existing: return error('ไม่พบโปรนี้',404)
  if unknown_products(cursor,data['product_ids']): return error('ไม่พบเมนูที่เลือก',404)
  # One that ran out on its own day stays off. Otherwise changing it to "until
  # switched off" would quietly start it again.
  on=promotion_is_on(existing)
  execute(cursor,'UPDATE promotions SET name=?,kind=?,quantity=?,price=?,one_day=?,activated_on=?,start_time=?,end_time=?,is_active=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(data['name'],data['kind'],data['quantity'],data['price'],data['one_day'],bangkok_today().isoformat() if on else None,data['start_time'],data['end_time'],1 if on else 0,promotion_id))
  link_promotion_products(cursor,promotion_id,data['product_ids'])
  saved=promotion_rows(cursor,current_store(),promotion_id)[0]
 return jsonify(saved)

@app.patch('/api/promotions/<int:promotion_id>/active')
def update_promotion_active(promotion_id):
 active=(request.get_json(silent=True) or {}).get('active')
 if not isinstance(active,bool): return error('สถานะโปรไม่ถูกต้อง')
 with transaction() as (_,cursor):
  if not owned_promotion(cursor,promotion_id): return error('ไม่พบโปรนี้',404)
  execute(cursor,'UPDATE promotions SET is_active=?,activated_on=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(1 if active else 0,bangkok_today().isoformat() if active else None,promotion_id))
  saved=promotion_rows(cursor,current_store(),promotion_id)[0]
 return jsonify(saved)

@app.delete('/api/promotions/<int:promotion_id>')
def delete_promotion(promotion_id):
 with transaction() as (_,cursor):
  if not owned_promotion(cursor,promotion_id): return error('ไม่พบโปรนี้',404)
  execute(cursor,'UPDATE promotions SET is_active=0,is_deleted=1,updated_at=CURRENT_TIMESTAMP WHERE id=?',(promotion_id,))
 return jsonify(id=promotion_id,deleted=True)

@app.get('/api/reports/close-day')
def close_day():
 report_date=request.args.get('date') or bangkok_today().isoformat(); store=current_store(); connection=connect_db()
 try:
  cursor=connection.cursor()
  order_rows=execute(cursor,'SELECT id,order_number,created_at,payment_method,subtotal,discount,total FROM orders WHERE store_id=? AND order_date=? AND status=\'completed\' ORDER BY created_at',(store,report_date)).fetchall()
  item_rows=execute(cursor,'SELECT oi.order_id,oi.product_name,oi.sku,oi.quantity,oi.giveaway_qty,oi.unit_price,oi.line_total FROM order_items oi JOIN orders o ON o.id=oi.order_id WHERE o.store_id=? AND o.order_date=? AND o.status=\'completed\' ORDER BY oi.id',(store,report_date)).fetchall()
  cost_rows=execute(cursor,'SELECT oi.quantity,p.cost_price FROM order_items oi JOIN orders o ON o.id=oi.order_id JOIN products p ON p.id=oi.product_id WHERE o.store_id=? AND o.order_date=? AND o.status=\'completed\'',(store,report_date)).fetchall()
 finally: connection.close()
 grouped={}
 for r in item_rows: grouped.setdefault(r['order_id'],[]).append({'name':r['product_name'],'code':r['sku'],'qty':r['quantity'],'giveawayQty':r['giveaway_qty'],'unitPrice':number(r['unit_price']),'lineTotal':number(r['line_total'])})
 orders=[{'orderNumber':r['order_number'],'time':local_timestamp(r['created_at']),'paymentMethod':r['payment_method'],'subtotal':number(r['subtotal']),'discount':number(r['discount']),'total':number(r['total']),'items':grouped.get(r['id'],[])} for r in order_rows]
 cash=sum(o['total'] for o in orders if o['paymentMethod']=='cash'); transfer=sum(o['total'] for o in orders if o['paymentMethod']!='cash')
 cost_total=sum(r['quantity']*number(r['cost_price'] or 0) for r in cost_rows)
 menus=[{'code':i['code'],'name':i['name'],'category':i['category'],'icon':i['icon'],'active':i['active'],'sold':i['sold'],'giveaway':i['giveaway'],'waste':i['waste'],'remaining':i['stockNow']} for i in stock_data(current_store(),report_date) if i['active'] or i['sold'] or i['giveaway'] or i['waste']]
 cash_day=cash_day_response(current_store(),report_date); opening_float=cash_day['openingFloat']
 return jsonify(date=report_date,orderCount=len(orders),subtotalAll=sum(o['subtotal'] for o in orders),discountAll=sum(o['discount'] for o in orders),cashTotal=cash,transferTotal=transfer,totalRevenue=cash+transfer,costTotal=cost_total,netProfit=(cash+transfer)-cost_total,openingFloat=opening_float,expectedCash=(opening_float+cash) if opening_float is not None else None,orders=orders,menuSummary=menus)

@app.get('/')
def index(): return send_from_directory(VANILLA_ROOT,'index.html')

@app.get('/next')
def react_index_redirect(): return redirect('/next/',code=308)

@app.get('/next/assets/<path:filename>')
def react_asset(filename):
 try: response=send_from_directory(REACT_ROOT / 'assets',filename)
 except NotFound: return '',404
 response.headers['Cache-Control']='public, max-age=31536000, immutable'
 return response

@app.get('/next/')
@app.get('/next/<path:route>')
def react_index(route=None):
 if route:
  try: response=send_from_directory(REACT_ROOT,route)
  except NotFound: response=None
  if response is not None:
   if route in {'sw.js','index.html','manifest.webmanifest'}: response.headers['Cache-Control']='no-cache'
   elif route.startswith('workbox-') and route.endswith('.js'): response.headers['Cache-Control']='public, max-age=31536000, immutable'
   else: response.headers['Cache-Control']='public, max-age=3600'
   return response
 response=send_from_directory(REACT_ROOT,'index.html')
 response.headers['Cache-Control']='no-cache'
 return response

@app.get('/api/offline-payment-config')
def offline_payment_config():
 """How this shop takes a transfer, and everything a till needs to show it offline.

 A shop that uploaded its own QR is paid through that picture; one that did not
 falls back to the deployment-wide PROMPTPAY_ID. Only the generated path can
 carry the amount, so the mode travels with the config: the till has to know
 whether to put the total in the QR or in front of the customer to type.
 """
 checksum=store_payment_qr_checksum(current_store())
 if checksum:
  payload={'configured':True,'mode':'image','version':1,'imageChecksum':checksum,'imageUrl':store_payment_qr_url(checksum)}
  response=jsonify(payload)
  response.headers['Cache-Control']='private, no-store'
  response.headers['X-Content-Type-Options']='nosniff'
  return response
 promptpay_id=os.getenv('PROMPTPAY_ID','').strip()
 configured=False
 merchant_account_info=None
 if promptpay_id:
  try:
   merchant_account_info=promptpay_merchant_account_info(promptpay_id)
   configured=True
  except PromptPayError:
   pass
 payload={'configured':configured,'mode':'promptpay' if configured else 'none','version':1}
 if merchant_account_info is not None:
  payload['merchantAccountInfo']=merchant_account_info
 response=jsonify(payload)
 response.headers['Cache-Control']='private, no-store'
 response.headers['X-Content-Type-Options']='nosniff'
 return response

@app.get('/logos/<path:filename>')
def store_logo(filename):
 """A shop's own mark. Public on purpose: it is shown before anyone signs in."""
 try: response=send_from_directory(VANILLA_ROOT / 'logos',filename)
 except NotFound: return '',404
 response.headers['Cache-Control']='public, max-age=86400'
 return response

@app.get('/<path:filename>')
def static_files(filename):
 if filename.startswith('api/'): return error('ไม่พบ API',404)
 if filename not in {'app.js','styles.css'}: return error('ไม่พบไฟล์',404)
 return send_from_directory(VANILLA_ROOT,filename)

init_schema()

if __name__=='__main__': app.run(host='127.0.0.1',port=int(os.getenv('PORT','8000')),debug=False)
