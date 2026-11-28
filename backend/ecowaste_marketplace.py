
"""EcoWaste Marketplace blueprint. Register with app.register_blueprint(marketplace_bp)."""
from decimal import Decimal, InvalidOperation
from flask import Blueprint, jsonify, request, session
import pymysql

marketplace_bp = Blueprint('marketplace', __name__)
_db_factory = None


def init_marketplace(db_factory):
    global _db_factory
    _db_factory = db_factory


def respond_error(message, status=400):
    return jsonify({'status': 'error', 'message': message}), status


def logged_in():
    return session.get('user_id') is not None


def user_id():
    return int(session['user_id'])


def money(value, positive=True):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or (positive and number <= 0) or number > Decimal('99999999.99'):
            return None
        return number.quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError, TypeError):
        return None


def serialize(row):
    for key, value in row.items():
        if isinstance(value, Decimal):
            row[key] = float(value)
        elif hasattr(value, 'isoformat'):
            row[key] = value.isoformat()
    return row


@marketplace_bp.route('/api/marketplace/listings', methods=['GET'])
def listings():
    conn = None
    try:
        conn = _db_factory()
        with conn.cursor() as cur:
            cur.execute('''SELECT id, user_id AS seller_id, material_type, title, description,
                        weight_kg, price, status, created_at
                        FROM marketplace_listings WHERE status = 'available'
                        ORDER BY created_at DESC LIMIT 100''')
            rows = cur.fetchall()
        return jsonify({'status': 'success', 'listings': [serialize(r) for r in rows]})
    except pymysql.MySQLError:
        return respond_error('Unable to load listings', 500)
    finally:
        if conn: conn.close()


@marketplace_bp.route('/api/marketplace/listings', methods=['POST'])
def create_listing():
    if not logged_in():
        return respond_error('Login required', 401)
    data = request.get_json(silent=True) or {}
    title = str(data.get('title') or '').strip()
    material = str(data.get('material_type') or '').strip()
    description = str(data.get('description') or '').strip()
    weight = money(data.get('weight_kg'))
    price = money(data.get('price'))
    if not title or len(title) > 150 or not material or len(material) > 50 or len(description) > 5000 or weight is None or price is None:
        return respond_error('Valid title, material, weight and price required')
    conn = None
    try:
        conn = _db_factory()
        with conn.cursor() as cur:
            cur.execute('''INSERT INTO marketplace_listings
                        (user_id, material_type, title, description, weight_kg, price, status)
                        VALUES (%s,%s,%s,%s,%s,%s,'available')''',
                        (user_id(), material, title, description, weight, price))
            listing_id = cur.lastrowid
        conn.commit()
        return jsonify({'status': 'success', 'listing_id': listing_id}), 201
    except pymysql.MySQLError:
        if conn: conn.rollback()
        return respond_error('Unable to create listing', 500)
    finally:
        if conn: conn.close()


@marketplace_bp.route('/api/marketplace/orders', methods=['POST'])
def place_order():
    if not logged_in():
        return respond_error('Login required', 401)
    data = request.get_json(silent=True) or {}
    try:
        listing_id = int(data.get('listing_id'))
        if listing_id <= 0: raise ValueError()
    except (ValueError, TypeError):
        return respond_error('Valid listing_id required')
    conn = None
    try:
        conn = _db_factory()
        conn.begin()
        with conn.cursor() as cur:
            cur.execute('''SELECT id, user_id, weight_kg, price, status
                        FROM marketplace_listings WHERE id=%s FOR UPDATE''', (listing_id,))
            listing = cur.fetchone()
            if not listing or listing['status'] != 'available':
                conn.rollback()
                return respond_error('Listing not available', 409)
            if int(listing['user_id']) == user_id():
                conn.rollback()
                return respond_error('You cannot buy your own listing', 403)
            cur.execute('''INSERT INTO marketplace_orders
                        (listing_id, buyer_id, seller_id, quantity_kg, total_price, status)
                        VALUES (%s,%s,%s,%s,%s,'pending')''',
                        (listing_id, user_id(), listing['user_id'], listing['weight_kg'], listing['price']))
            order_id = cur.lastrowid
            cur.execute("UPDATE marketplace_listings SET status='reserved' WHERE id=%s", (listing_id,))
        conn.commit()
        return jsonify({'status': 'success', 'order_id': order_id}), 201
    except pymysql.MySQLError:
        if conn: conn.rollback()
        return respond_error('Unable to place order', 500)
    finally:
        if conn: conn.close()


@marketplace_bp.route('/api/marketplace/orders', methods=['GET'])
def my_orders():
    if not logged_in():
        return respond_error('Login required', 401)

    conn = None

    try:
        conn = _db_factory()

        with conn.cursor() as cur:
            cur.execute('''
                SELECT
                    o.order_id,
                    o.listing_id,
                    o.buyer_id,
                    o.seller_id,
                    o.quantity_kg,
                    o.total_price,
                    o.status,
                    o.created_at,
                    o.buyer_confirmed,
                    o.seller_confirmed,
                    o.completed_at,
                    l.title,
                    l.material_type,
                    p.payment_id,
                    p.payment_method,
                    p.transaction_id,
                    COALESCE(
                        p.payment_status, 'unpaid'
                    ) AS payment_status,
                    p.amount AS payment_amount,
                    p.is_simulated,
                    p.paid_at

                FROM marketplace_orders o

                JOIN marketplace_listings l
                    ON l.id = o.listing_id

                LEFT JOIN marketplace_payments p
                    ON p.order_id = o.order_id

                WHERE o.buyer_id=%s OR o.seller_id=%s

                ORDER BY o.created_at DESC
                LIMIT 100
            ''', (user_id(), user_id()))

            rows = cur.fetchall()

        return jsonify({
            'status': 'success',
            'orders': [serialize(r) for r in rows]
        })

    except pymysql.MySQLError:
        return respond_error('Unable to load orders', 500)

    finally:
        if conn:
            conn.close()


@marketplace_bp.route('/api/marketplace/orders/<int:order_id>/decision', methods=['POST'])
def decide_order(order_id):
    if not logged_in():
        return respond_error('Login required', 401)
    action = (request.get_json(silent=True) or {}).get('action')
    if action not in ('accept', 'reject'):
        return respond_error('action must be accept or reject')
    conn = None
    try:
        conn = _db_factory()
        conn.begin()
        with conn.cursor() as cur:
            cur.execute('SELECT * FROM marketplace_orders WHERE order_id=%s FOR UPDATE', (order_id,))
            order = cur.fetchone()
            if not order:
                conn.rollback()
                return respond_error('Order not found', 404)
            if int(order['seller_id']) != user_id():
                conn.rollback()
                return respond_error('Only seller can decide', 403)
            if order['status'] != 'pending':
                conn.rollback()
                return respond_error('Order already processed', 409)
            status = 'accepted' if action == 'accept' else 'rejected'
            cur.execute('UPDATE marketplace_orders SET status=%s WHERE order_id=%s', (status, order_id))
            if action == 'reject':
                cur.execute("UPDATE marketplace_listings SET status='available' WHERE id=%s AND status='reserved'", (order['listing_id'],))
            else:
                cur.execute("UPDATE marketplace_listings SET status='sold' WHERE id=%s AND status='reserved'", (order['listing_id'],))
        conn.commit()
        return jsonify({'status': 'success', 'order_status': status})
    except pymysql.MySQLError:
        if conn: conn.rollback()
        return respond_error('Unable to update order', 500)
    finally:
        if conn: conn.close()
@marketplace_bp.route('/api/marketplace/orders/<int:order_id>/confirm', methods=['POST'])
def confirm_transaction(order_id):
    if not logged_in():
        return respond_error('Login required', 401)

    conn = None

    try:
        conn = _db_factory()
        conn.begin()

        with conn.cursor() as cur:
            cur.execute(
                'SELECT * FROM marketplace_orders WHERE order_id=%s FOR UPDATE',
                (order_id,)
            )

            order = cur.fetchone()

            if not order:
                conn.rollback()
                return respond_error('Order not found', 404)

            current_user = user_id()

            is_buyer = int(order['buyer_id']) == current_user
            is_seller = int(order['seller_id']) == current_user

            if not is_buyer and not is_seller:
                conn.rollback()
                return respond_error('Access denied', 403)

            if order['status'] != 'accepted':
                conn.rollback()
                return respond_error('Only accepted orders can be confirmed', 409)
            cur.execute(
                'SELECT * FROM marketplace_payments WHERE order_id=%s FOR UPDATE',
                (order_id,)
            )

            payment = cur.fetchone()

            if not payment:
                conn.rollback()
                return respond_error(
                    'Please select a payment method first', 409
                )

            if payment['payment_status'] != 'paid':
                if (
                    payment['payment_method'] == 'cash'
                    and payment['payment_status'] == 'pending'
                    and is_seller
                ):
                    cur.execute(
                        """
                        UPDATE marketplace_payments
                        SET payment_status='paid',
                            paid_at=NOW()
                        WHERE order_id=%s
                        """,
                        (order_id,)
                    )
                else:
                    conn.rollback()
                    return respond_error(
                        'Payment must be completed first', 409
                    )
            if is_buyer:
                cur.execute(
                    'UPDATE marketplace_orders SET buyer_confirmed=1 WHERE order_id=%s',
                    (order_id,)
                )

            elif is_seller:
                cur.execute(
                    'UPDATE marketplace_orders SET seller_confirmed=1 WHERE order_id=%s',
                    (order_id,)
                )

            cur.execute(
                'SELECT buyer_confirmed, seller_confirmed FROM marketplace_orders WHERE order_id=%s',
                (order_id,)
            )

            confirmation = cur.fetchone()
            status = 'accepted'

            if confirmation['buyer_confirmed'] and confirmation['seller_confirmed']:
                cur.execute(
                    """
                    UPDATE marketplace_orders
                    SET status='completed', completed_at=NOW()
                    WHERE order_id=%s
                    """,
                    (order_id,)
                )

                status = 'completed'

        conn.commit()

        return jsonify({
            'status': 'success',
            'message': 'Confirmation saved successfully',
            'order_status': status,
            'buyer_confirmed': confirmation['buyer_confirmed'],
            'seller_confirmed': confirmation['seller_confirmed']
        })

    except pymysql.MySQLError:
        if conn:
            conn.rollback()

        return respond_error('Unable to confirm transaction', 500)

    finally:
        if conn:
            conn.close()
@marketplace_bp.route('/api/marketplace/orders/<int:order_id>/pay', methods=['POST'])
def pay_marketplace_order(order_id):
    import uuid

    if not logged_in():
        return respond_error('Login required', 401)

    data = request.get_json(silent=True) or {}
    method = data.get('payment_method')

    if method not in ('bkash', 'nagad', 'rocket', 'card', 'cash'):
        return respond_error('Invalid payment method', 400)

    conn = None

    try:
        conn = _db_factory()
        conn.begin()

        with conn.cursor() as cur:
            cur.execute(
                'SELECT * FROM marketplace_orders WHERE order_id=%s FOR UPDATE',
                (order_id,)
            )

            order = cur.fetchone()

            if not order:
                conn.rollback()
                return respond_error('Order not found', 404)

            if int(order['buyer_id']) != user_id():
                conn.rollback()
                return respond_error('Only buyer can pay', 403)

            if order['status'] != 'accepted':
                conn.rollback()
                return respond_error('Order must be accepted first', 409)

            cur.execute(
                'SELECT payment_id FROM marketplace_payments WHERE order_id=%s',
                (order_id,)
            )

            if cur.fetchone():
                conn.rollback()
                return respond_error('Payment already recorded', 409)

            transaction_id = 'DEMO-' + uuid.uuid4().hex.upper()

            payment_status = 'pending' if method == 'cash' else 'paid'

            cur.execute("""
                INSERT INTO marketplace_payments
                (
                    order_id,
                    buyer_id,
                    seller_id,
                    amount,
                    payment_method,
                    transaction_id,
                    payment_status,
                    is_simulated,
                    paid_at
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s, 1,
                    CASE WHEN %s = 'paid' THEN NOW() ELSE NULL END
                )
            """, (
                order_id,
                order['buyer_id'],
                order['seller_id'],
                order['total_price'],
                method,
                transaction_id,
                payment_status,
                payment_status
            ))

        conn.commit()

        return jsonify({
            'status': 'success',
            'transaction_id': transaction_id,
            'payment_status': payment_status,
            'payment_method': method,
            'is_simulated': True,
            'message': 'Demo payment recorded successfully'
        })

    except pymysql.MySQLError:
        if conn:
            conn.rollback()

        return respond_error('Payment failed', 500)

    finally:
        if conn:
            conn.close()
@marketplace_bp.route('/api/marketplace/admin/orders', methods=['GET'])
def admin_orders():
    if not logged_in() or session.get('user_role') != 'admin':
        return respond_error('Admin access required', 403)

    conn = None

    try:
        conn = _db_factory()

        with conn.cursor() as cur:
            cur.execute('''
                SELECT
                    o.order_id,
                    o.listing_id,
                    o.buyer_id,
                    o.seller_id,
                    o.quantity_kg,
                    o.total_price,
                    o.status,
                    o.created_at,
                    o.buyer_confirmed,
                    o.seller_confirmed,
                    o.completed_at,
                    l.title,
                    b.full_name AS buyer_name,
                    s.full_name AS seller_name,
                    p.payment_id,
                    p.payment_method,
                    p.amount AS payment_amount,
                    p.transaction_id,
                    COALESCE(
                        p.payment_status, 'unpaid'
                    ) AS payment_status,
                    p.is_simulated,
                    p.paid_at

                FROM marketplace_orders o

                JOIN marketplace_listings l
                    ON l.id = o.listing_id

                LEFT JOIN users b
                    ON b.id = o.buyer_id

                LEFT JOIN users s
                    ON s.id = o.seller_id

                LEFT JOIN marketplace_payments p
                    ON p.order_id = o.order_id

                ORDER BY o.created_at DESC
                LIMIT 200
            ''')

            rows = cur.fetchall()

        return jsonify({
            'status': 'success',
            'orders': [serialize(r) for r in rows]
        })

    except pymysql.MySQLError:
        return respond_error(
            'Unable to load admin orders', 500
        )

    finally:
        if conn:
            conn.close()
