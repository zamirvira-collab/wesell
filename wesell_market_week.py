"""Dealer-specific Marketplace preparation. No automated calls to Facebook."""
from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo

PACIFIC = ZoneInfo('America/Los_Angeles')


def plan(conn, dealer_id, now, action='', vehicle=None):
    # Serialize concurrent tabs for this dealer, including completion checks.
    dealer = conn.execute("SELECT name, city, approved, zip_code FROM dealers WHERE id=? FOR UPDATE", (dealer_id,)).fetchone()
    if not dealer or not dealer['approved']:
        raise ValueError('An approved dealership is required.')
    conn.execute("""CREATE TABLE IF NOT EXISTS wesell_market_week (
        dealer_id BIGINT NOT NULL, vehicle_id BIGINT NOT NULL, due_date DATE NOT NULL,
        last_done DATE, PRIMARY KEY(dealer_id,vehicle_id))""")
    cars = conn.execute("""SELECT v.id,v.year,v.make,v.model,v.trim,v.price,v.mileage,v.description,v.zip_code,v.image_url,
        s.exterior,s.history_flags,
        w.due_date,w.last_done FROM vehicles v
        LEFT JOIN wesell_market_week w ON w.dealer_id=v.dealer_id AND w.vehicle_id=v.id
        LEFT JOIN wesell_shopper_vehicle_details s ON s.vehicle_id=v.id AND s.identity=(
            CAST(v.year AS TEXT) || '|' || LOWER(TRIM(v.make)) || '|' ||
            LOWER(TRIM(v.model)) || '|' || LOWER(TRIM(COALESCE(v.trim, ''))) || '|' ||
            LOWER(TRIM(COALESCE(v.vin, ''))))
        WHERE v.dealer_id=? AND v.active=1 AND NOT EXISTS (
            SELECT 1 FROM leads l WHERE l.dealer_id=v.dealer_id AND l.vehicle_id=v.id
            AND l.status IN ('sold_verified','sold_pending'))
        ORDER BY v.id""",(dealer_id,)).fetchall()
    today = now.date()
    first = today if now.hour < 19 else today + timedelta(days=1)
    days = [first + timedelta(days=i) for i in range(7)]
    loads = [0]*7
    result = []
    handled = False
    for row in cars:
        if row['due_date']:
            slot = date.fromisoformat(str(row['due_date']))
            loads[(slot-first).days % 7] += 1
    for row in cars:
        key = (dealer_id,row['id'])
        last = row['last_done']
        if row['due_date']:
            due = date.fromisoformat(str(row['due_date']))
        else:
            # Spread the extra vehicles across the week.
            index = min((0,2,4,6,1,3,5),key=loads.__getitem__)
            loads[index] += 1
            due = days[index]
            conn.execute("INSERT INTO wesell_market_week(dealer_id,vehicle_id,due_date) VALUES(?,?,?)",key+(due.isoformat(),))
        if action=='done' and row['id']==vehicle:
            if due>today or (due==today and now.hour<19):
                raise ValueError('This vehicle is not due yet. Refresh the schedule.')
            last=today
            due=today+timedelta(days=7)
            conn.execute("UPDATE wesell_market_week SET due_date=?,last_done=? WHERE dealer_id=? AND vehicle_id=?",
                         (due.isoformat(),today.isoformat())+key)
            handled=True
        title=' '.join(str(row[k]) for k in ('year','make','model','trim') if row[k])
        lines=[title]
        if row['price'] and row['price']>0:
            lines.append('$'+format(row['price'],','))
        if row['mileage'] is not None:
            lines.append(format(row['mileage'],',')+' mi')
        lines.extend([dealer['name'],dealer['city'],row['description']])
        fields = {k: str(row[k]) if row[k] is not None else '' for k in
                  ('year','make','model','trim','mileage','price','exterior','description')}
        fields.update(location=row['zip_code'] or dealer['zip_code'] or dealer['city'] or '',
                      owners='1' if 'one_owner' in (row['history_flags'] or '').split(',') else '')
        result.append(dict(fields=fields,photo=row['image_url'] or '',id=row['id'],title=title,ad='\n'.join(str(x) for x in lines if x),
                           due=due.isoformat(),last=str(last) if last else None,
                           ready=due<today or (due==today and now.hour>=19)))
    if action=='done' and not handled:
        raise ValueError('This vehicle is no longer available. Refresh the schedule.')
    conn.commit()
    return dict(dealer=dealer_id,today=str(today),first=str(first),items=result)


def register(app,db,login_required):
    from flask import g, request, jsonify, abort

    @app.post('/dealer/market-week')
    @login_required('dealer')
    def wesell_market_week():
        dealer_id=g.user['dealer_id']
        if not dealer_id:
            abort(403)
        try:
            result=plan(db(),dealer_id,datetime.now(PACIFIC),request.form.get('action',''),request.form.get('vehicle',type=int))
            response=jsonify(result)
        except ValueError as exc:
            db().rollback()
            response=jsonify(error=str(exc))
            response.status_code=409
        response.headers['Cache-Control']='private, no-store'
        return response
