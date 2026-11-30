import os
import re
import sqlite3
from collections import deque
from flask import Flask, render_template, request, redirect, url_for, session, flash
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'barangay_secret_key_prod')

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_FOLDER = os.path.join(BASE_DIR, 'databases')
os.makedirs(DB_FOLDER, exist_ok=True)

DEFAULT_BARANGAYS = [
    ("Alangilan", "Batangas City", "Batangas"),
    ("Bagong Pook", "Lipa City", "Batangas"),
    ("Bagong Pook", "Rosario", "Batangas"),
    ("Mayuro", "Rosario", "Batangas"),
]


def slugify(text):
    return re.sub(r'[^a-z0-9]+', '_', text.strip().lower()).strip('_')


def compact_slug(text):
    return re.sub(r'[^a-z0-9]+', '', text.strip().lower())


def get_brgy_credentials(brgy_name, city_name):
    b_compact = compact_slug(brgy_name)
    c_compact = compact_slug(city_name)
    db_key = f"{slugify(brgy_name)}_{slugify(city_name)}"
    admin_id = f"{b_compact}{c_compact}"      # e.g., mayurorosario
    default_pass = f"{b_compact}{c_compact}"  # e.g., mayurorosario
    return db_key, admin_id, default_pass


def get_db_path(db_key):
    safe_key = slugify(db_key)
    return os.path.join(DB_FOLDER, f"{safe_key}.db")


def get_db(db_key):
    conn = sqlite3.connect(get_db_path(db_key))
    conn.row_factory = sqlite3.Row
    return conn


def init_brgy_db(brgy_name, city_name, province_name="Batangas"):
    db_key, admin_id, default_pass = get_brgy_credentials(brgy_name, city_name)
    full_brgy_address = f"{brgy_name.strip().title()}, {city_name.strip().title()}, {province_name.strip().title()}"
    conn = get_db(db_key)
    cursor = conn.cursor()

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS brgy_info (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            brgy_name TEXT NOT NULL,
            city_name TEXT NOT NULL,
            province_name TEXT NOT NULL DEFAULT 'Batangas',
            admin_id TEXT NOT NULL
        )
    ''')

    cursor.execute("PRAGMA table_info(brgy_info)")
    cols = [c[1] for c in cursor.fetchall()]
    if 'province_name' not in cols:
        cursor.execute("ALTER TABLE brgy_info ADD COLUMN province_name TEXT NOT NULL DEFAULT 'Batangas'")

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS residents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            firstname TEXT NOT NULL,
            surname TEXT NOT NULL,
            address TEXT NOT NULL,
            contact TEXT NOT NULL,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'resident'
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ref_id TEXT UNIQUE NOT NULL,
            username TEXT NOT NULL,
            doc_type TEXT NOT NULL,
            purpose TEXT NOT NULL,
            urgency TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    cursor.execute('''
        INSERT OR IGNORE INTO brgy_info (id, brgy_name, city_name, province_name, admin_id)
        VALUES (1, ?, ?, ?, ?)
    ''', (brgy_name.strip().title(), city_name.strip().title(), province_name.strip().title(), admin_id))

    cursor.execute(
        "UPDATE brgy_info SET province_name = ? WHERE id = 1",
        (province_name.strip().title(),)
    )

    hashed_pw = generate_password_hash(default_pass)
    cursor.execute('''
        INSERT OR IGNORE INTO residents (firstname, surname, address, contact, username, password, role)
        VALUES (?, ?, ?, ?, ?, ?, 'admin')
    ''', (
        brgy_name.strip().title(),
        full_brgy_address,
        full_brgy_address,
        "09000000000",
        admin_id,
        hashed_pw
    ))

    cursor.execute(
        "UPDATE residents SET surname = ?, address = ? WHERE role = 'admin'",
        (full_brgy_address, full_brgy_address)
    )

    conn.commit()
    conn.close()
    return db_key, admin_id, default_pass


# Pre-seed default barangays on startup
for b_name, c_name, p_name in DEFAULT_BARANGAYS:
    init_brgy_db(b_name, c_name, p_name)


def list_registered_barangays():
    barangays = []
    if not os.path.exists(DB_FOLDER):
        return barangays
    for fname in sorted(os.listdir(DB_FOLDER)):
        if fname.endswith('.db'):
            db_key = fname[:-3]
            try:
                conn = get_db(db_key)
                info = conn.execute("SELECT * FROM brgy_info WHERE id = 1").fetchone()
                conn.close()
                if info:
                    info_d = dict(info)
                    prov = info_d.get('province_name', 'Batangas')
                    full_addr = f"{info_d['brgy_name']}, {info_d['city_name']}, {prov}"
                    barangays.append({
                        'db_key': db_key,
                        'brgy_name': info_d['brgy_name'],
                        'city_name': info_d['city_name'],
                        'province_name': prov,
                        'label': f"Brgy. {info_d['brgy_name']}, {info_d['city_name']}",
                        'brgy_address': full_addr,
                        'admin_id': info_d['admin_id']
                    })
            except sqlite3.Error:
                continue
    return barangays


# --- Pure Python Data Structures & Algorithms ---

def get_fifo_queues(db_key):
    conn = get_db(db_key)
    rows = conn.execute("SELECT * FROM requests").fetchall()
    conn.close()

    urgent_deque = deque()
    standard_deque = deque()

    for row in rows:
        item = dict(row)
        if item['status'] == 'Pending':
            if item['urgency'] == 'Urgent':
                urgent_deque.append(item)
            else:
                standard_deque.append(item)

    return list(urgent_deque), list(standard_deque)


def merge_sort_residents(arr, reverse=False):
    if len(arr) <= 1:
        return arr
    mid = len(arr) // 2
    left = merge_sort_residents(arr[:mid], reverse)
    right = merge_sort_residents(arr[mid:], reverse)
    return _merge(left, right, reverse)


def _merge(left, right, reverse):
    result = []
    i = j = 0
    while i < len(left) and j < len(right):
        l_key = (left[i]['surname'].lower(), left[i]['firstname'].lower())
        r_key = (right[j]['surname'].lower(), right[j]['firstname'].lower())
        condition = (l_key >= r_key) if reverse else (l_key <= r_key)
        if condition:
            result.append(left[i])
            i += 1
        else:
            result.append(right[j])
            j += 1
    result.extend(left[i:])
    result.extend(right[j:])
    return result


def binary_search_residents(sorted_residents, target_surname):
    """
    O(log n) Binary Search on a Merge-Sorted list of resident dicts (sorted by surname).
    Returns all matching resident records with the exact surname, or an empty list.
    """
    target = target_surname.strip().lower()
    low = 0
    high = len(sorted_residents) - 1
    found_index = -1

    while low <= high:
        mid = (low + high) // 2
        mid_surname = (sorted_residents[mid].get('surname') or '').strip().lower()

        if mid_surname == target:
            found_index = mid
            break
        elif mid_surname < target:
            low = mid + 1
        else:
            high = mid - 1

    if found_index == -1:
        return []

    matches = [sorted_residents[found_index]]

    left = found_index - 1
    while left >= 0 and (sorted_residents[left].get('surname') or '').strip().lower() == target:
        matches.insert(0, sorted_residents[left])
        left -= 1

    right = found_index + 1
    while right < len(sorted_residents) and (sorted_residents[right].get('surname') or '').strip().lower() == target:
        matches.append(sorted_residents[right])
        right += 1

    return matches


def get_sorted_residents(db_key, order='ASC'):
    conn = get_db(db_key)
    rows = conn.execute("SELECT * FROM residents").fetchall()
    conn.close()

    non_admins = [dict(r) for r in rows if r['role'] != 'admin']
    return merge_sort_residents(non_admins, reverse=(order == 'DESC'))


def get_linked_list_nodes(db_key):
    conn = get_db(db_key)
    requests_list = conn.execute("SELECT * FROM requests").fetchall()
    conn.close()

    nodes = []
    prev_ref = None
    for req in requests_list:
        node = dict(req)
        node['prev_ref'] = prev_ref
        node['next_ref'] = None
        if nodes:
            nodes[-1]['next_ref'] = node['ref_id']
        nodes.append(node)
        prev_ref = node['ref_id']
    return nodes


# --- Routes ---

@app.route('/')
def index():
    if 'user' in session:
        if session['user'].get('role') == 'admin':
            return redirect(url_for('admin_portal'))
        return redirect(url_for('resident_portal'))
    return redirect(url_for('login'))


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip().lower()
        password = request.form.get('password', '').strip()

        barangays = list_registered_barangays()
        matched_user = None
        matched_db_key = None
        matched_brgy_label = None
        matched_brgy_address = None

        for b in barangays:
            db_key = b['db_key']
            conn = get_db(db_key)
            user = conn.execute(
                "SELECT * FROM residents WHERE LOWER(username) = ?", (username,)
            ).fetchone()
            conn.close()

            if user and check_password_hash(user['password'], password):
                matched_user = dict(user)
                matched_db_key = db_key
                matched_brgy_label = b['label']
                matched_brgy_address = b['brgy_address']
                break

        if matched_user:
            session['user'] = {
                'id': matched_user['id'],
                'username': matched_user['username'],
                'firstname': matched_user.get('firstname', ''),
                'surname': matched_user.get('surname', ''),
                'role': matched_user['role'],
                'db_key': matched_db_key,
                'brgy_label': matched_brgy_label,
                'brgy_address': matched_brgy_address
            }
            flash(f"Signed in to {matched_brgy_address}!", 'success')
            if matched_user['role'] == 'admin':
                return redirect(url_for('admin_portal'))
            return redirect(url_for('resident_portal'))
        else:
            flash('Invalid username/email or password.', 'error')

    return render_template('login.html')


@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        firstname = request.form.get('firstname', '').strip()
        surname = request.form.get('surname', '').strip()
        address = request.form.get('address', '').strip()
        brgy_name = request.form.get('brgy_name', '').strip()
        city_name = request.form.get('city_name', '').strip()
        province_name = request.form.get('province_name', 'Batangas').strip()
        contact = request.form.get('contact', '').strip()
        username = request.form.get('username', '').strip().lower()
        password = request.form.get('password', '').strip()

        if not brgy_name or not city_name or not address:
            flash('Please select your Province, City/Municipality, and Barangay.', 'error')
            return render_template('register.html')

        if not username or not password:
            flash('Please fill in all required fields.', 'error')
            return render_template('register.html')

        for b in list_registered_barangays():
            check_conn = get_db(b['db_key'])
            exists = check_conn.execute(
                "SELECT id FROM residents WHERE LOWER(username) = ?", (username,)
            ).fetchone()
            check_conn.close()
            if exists:
                flash('That username is already taken. Please choose another one.', 'error')
                return render_template('register.html')

        db_key, admin_id, _ = init_brgy_db(brgy_name, city_name, province_name)

        if username == admin_id:
            flash('That username is reserved for the Barangay Admin.', 'error')
            return render_template('register.html')

        hashed_pw = generate_password_hash(password)
        conn = get_db(db_key)
        try:
            conn.execute('''
                INSERT INTO residents (firstname, surname, address, contact, username, password, role)
                VALUES (?, ?, ?, ?, ?, ?, 'resident')
            ''', (firstname, surname, address, contact, username, hashed_pw))
            conn.commit()
            flash(f'Account automatically saved to {brgy_name}, {city_name}, {province_name}! Please sign in.', 'success')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('Username already exists.', 'error')
        finally:
            conn.close()

    return render_template('register.html')


@app.route('/resident', methods=['GET', 'POST'])
def resident_portal():
    if 'user' not in session or session['user'].get('role') != 'resident':
        flash('Please login as a resident.', 'error')
        return redirect(url_for('login'))

    user = session['user']
    db_key = user['db_key']
    conn = get_db(db_key)

    db_user = conn.execute('SELECT id FROM residents WHERE username = ?', (user['username'],)).fetchone()
    if not db_user:
        conn.close()
        session.clear()
        flash('Session expired. Please sign in again.', 'info')
        return redirect(url_for('login'))

    if request.method == 'POST':
        doc_type = request.form.get('doc_type', '').strip()
        purpose = request.form.get('purpose', '').strip()
        urgency = request.form.get('urgency', 'Standard').strip()

        max_row = conn.execute('SELECT MAX(id) FROM requests').fetchone()
        next_num = (max_row[0] or 0) + 1
        ref_id = f"REQ-{1000 + next_num}"

        conn.execute('''
            INSERT INTO requests (ref_id, username, doc_type, purpose, urgency, status)
            VALUES (?, ?, ?, ?, ?, 'Pending')
        ''', (ref_id, user['username'], doc_type, purpose, urgency))
        conn.commit()
        conn.close()

        flash(f'Request submitted to {user["brgy_address"]}! Reference ID: {ref_id}', 'success')
        return redirect(url_for('resident_portal'))

    my_requests_rows = conn.execute(
        'SELECT * FROM requests WHERE username = ? ORDER BY id DESC',
        (user['username'],)
    ).fetchall()
    conn.close()

    urgent_queue, standard_queue = get_fifo_queues(db_key)
    requests_with_pos = []

    for req in my_requests_rows:
        r_dict = dict(req)
        if r_dict['status'] == 'Pending':
            if r_dict['urgency'] == 'Urgent':
                pos = next((i + 1 for i, q in enumerate(urgent_queue) if q['ref_id'] == r_dict['ref_id']), None)
                r_dict['queue_pos'] = f"Urgent #{pos}" if pos else '-'
            else:
                pos = next((i + 1 for i, q in enumerate(standard_queue) if q['ref_id'] == r_dict['ref_id']), None)
                r_dict['queue_pos'] = f"Standard #{pos}" if pos else '-'
        else:
            r_dict['queue_pos'] = '-'
        requests_with_pos.append(r_dict)

    return render_template('resident.html', user=user, requests=requests_with_pos)


@app.route('/admin')
def admin_portal():
    user = session.get('user')
    if not user or user.get('role') != 'admin':
        flash('Admin access required.', 'error')
        return redirect(url_for('login'))

    db_key = user['db_key']
    urgent_queue, standard_queue = get_fifo_queues(db_key)
    all_requests = get_linked_list_nodes(db_key)

    # Step 1: Merge Sort ascending first (required precondition for Binary Search)
    sorted_asc = get_sorted_residents(db_key, order='ASC')

    search_query = request.args.get('q', '').strip()
    sort_order = request.args.get('sort', 'asc')
    search_method = ""

    # Step 2: Binary Search (exact surname) or Linear Search (partial match)
    if search_query:
        exact_matches = binary_search_residents(sorted_asc, search_query)
        if exact_matches:
            filtered_residents = exact_matches
            search_method = "Binary Search — O(log n)"
        else:
            q_lower = search_query.lower()
            filtered_residents = [
                r for r in sorted_asc
                if q_lower in (r.get('surname') or '').lower()
                or q_lower in (r.get('firstname') or '').lower()
                or q_lower in (r.get('username') or '').lower()
                or q_lower in (r.get('address') or '').lower()
            ]
            search_method = "Linear Search — O(n)"
    else:
        filtered_residents = sorted_asc

    if sort_order == 'desc':
        filtered_residents = list(reversed(filtered_residents))

    undo_stack = session.get('undo_stack', [])

    return render_template(
        'admin.html',
        urgent_queue=urgent_queue,
        standard_queue=standard_queue,
        all_requests=all_requests,
        residents=filtered_residents,
        search_query=search_query,
        search_method=search_method,
        sort_order=sort_order,
        undo_count=len(undo_stack)
    )


@app.route('/admin/dequeue/<string:queue_type>', methods=['POST'])
def dequeue_request(queue_type):
    if 'user' not in session or session['user'].get('role') != 'admin':
        return redirect(url_for('login'))

    db_key = session['user']['db_key']
    urgent_queue, standard_queue = get_fifo_queues(db_key)
    target_queue = urgent_queue if queue_type == 'urgent' else standard_queue

    if target_queue:
        next_req = target_queue[0]
        conn = get_db(db_key)
        conn.execute("UPDATE requests SET status = 'Completed' WHERE id = ?", (next_req['id'],))
        conn.commit()
        conn.close()

        undo_stack = session.get('undo_stack', [])
        undo_stack.append({
            'action': 'DEQUEUE',
            'req_id': next_req['id'],
            'ref_id': next_req['ref_id'],
            'previous_status': 'Pending'
        })
        session['undo_stack'] = undo_stack
        flash(f"Completed {queue_type.capitalize()} request {next_req['ref_id']}.", "success")
    else:
        flash(f"No pending requests in the {queue_type} queue!", "info")

    return redirect(url_for('admin_portal'))


@app.route('/admin/undo', methods=['POST'])
def undo_action():
    if 'user' not in session or session['user'].get('role') != 'admin':
        return redirect(url_for('login'))

    db_key = session['user']['db_key']
    undo_stack = session.get('undo_stack', [])
    if undo_stack:
        last_action = undo_stack.pop()
        conn = get_db(db_key)
        conn.execute(
            "UPDATE requests SET status = ? WHERE id = ?",
            (last_action['previous_status'], last_action['req_id'])
        )
        conn.commit()
        conn.close()

        session['undo_stack'] = undo_stack
        flash(f"Undid last action for {last_action['ref_id']}.", "info")
    else:
        flash("Nothing to undo!", "info")

    return redirect(url_for('admin_portal'))


@app.route('/admin/cancel/<int:req_id>', methods=['POST'])
def remove_node(req_id):
    if 'user' not in session or session['user'].get('role') != 'admin':
        return redirect(url_for('login'))

    db_key = session['user']['db_key']
    conn = get_db(db_key)
    req = conn.execute("SELECT * FROM requests WHERE id = ?", (req_id,)).fetchone()
    if req:
        conn.execute("UPDATE requests SET status = 'Cancelled' WHERE id = ?", (req_id,))
        conn.commit()

        undo_stack = session.get('undo_stack', [])
        undo_stack.append({
            'action': 'CANCEL',
            'req_id': req['id'],
            'ref_id': req['ref_id'],
            'previous_status': req['status']
        })
        session['undo_stack'] = undo_stack
        flash(f"Cancelled request {req['ref_id']}.", "warning")

    conn.close()
    return redirect(url_for('admin_portal'))


@app.route('/track', methods=['GET', 'POST'])
def track():
    barangays = list_registered_barangays()
    selected_brgy = (
        session['user']['db_key'] if 'user' in session
        else (barangays[0]['db_key'] if barangays else '')
    )
    result_node = None
    searched_ref = None

    if request.method == 'POST':
        selected_brgy = request.form.get('db_key', selected_brgy).strip()
        searched_ref = request.form.get('ref_id', '').strip().upper()
        if selected_brgy and os.path.exists(get_db_path(selected_brgy)):
            nodes = get_linked_list_nodes(selected_brgy)
            result_node = next((n for n in nodes if n['ref_id'].upper() == searched_ref), None)

    return render_template(
        'track.html',
        barangays=barangays,
        selected_brgy=selected_brgy,
        result=result_node,
        searched_ref=searched_ref
    )


@app.route('/residents')
def residents_list():
    user = session.get('user')
    if not user or user.get('role') != 'admin':
        flash('Admin access required.', 'error')
        return redirect(url_for('login'))

    db_key = user['db_key']
    sorted_residents = get_sorted_residents(db_key, order='ASC')

    search_query = request.args.get('q', '').strip()
    search_method = "Merge Sort"

    if search_query:
        exact_matches = binary_search_residents(sorted_residents, search_query)
        if exact_matches:
            sorted_residents = exact_matches
            search_method = "Binary Search"
        else:
            q_lower = search_query.lower()
            sorted_residents = [
                r for r in sorted_residents
                if q_lower in (r.get('firstname') or '').lower()
                or q_lower in (r.get('surname') or '').lower()
                or q_lower in (r.get('username') or '').lower()
                or q_lower in (r.get('address') or '').lower()
            ]
            search_method = "Linear Search"

    return render_template(
        'residents.html',
        residents=sorted_residents,
        search_query=search_query,
        search_method=search_method,
        total_residents=len(sorted_residents)
    )

@app.route('/logout', methods=['GET', 'POST'])
def logout():
    session.clear()
    flash('Logged out successfully.', 'info')
    return redirect(url_for('login'))


if __name__ == '__main__':
    app.run(debug=True, port=5000)