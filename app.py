import os
import sqlite3
import csv
import io
import json
from datetime import datetime
from functools import wraps

from flask import (
    Flask, render_template, request, redirect,
    url_for, session, flash, send_from_directory, abort,
    jsonify, send_file
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = "/data/site.db"
UPLOAD_DIR = os.path.join(BASE_DIR, "static", "uploads")
ALLOWED_EXT = {"png", "jpg", "jpeg", "gif", "webp"}
MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # 5 MB

os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__)
app.secret_key = "change-me-in-production"
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH

STATUSES = [
    "Новая", "Рассчитана", "Ожидает предоплаты",
    "Подтверждена", "Выполнена", "Отменена"
]


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        with open(os.path.join(BASE_DIR, "schema.sql"), encoding="utf-8") as f:
            conn.executescript(f.read())

        cur = conn.cursor()

        # 1. Создаём админа, если его нет
        cur.execute("SELECT id FROM admin_users WHERE username = ?", ("admin",))
        if cur.fetchone() is None:
            cur.execute(
                "INSERT INTO admin_users (username, password_hash) VALUES (?, ?)",
                ("admin", generate_password_hash("admin123")),
            )

        # 2. Заполняем справочники, если таблица категорий пустая
        cur.execute("SELECT COUNT(*) FROM categories")
        if cur.fetchone()[0] == 0:
            cur.executemany(
                "INSERT INTO categories (name) VALUES (?)",
                [("Торт",), ("Бенто-торт",), ("Десертный стол",), ("Печенье",)]
            )
            cur.executemany(
                "INSERT INTO ingredients (name, is_allergen) VALUES (?, ?)",
                [("Бисквит", 0), ("Крем", 0), ("Шоколад", 0),
                 ("Орехи", 1), ("Ягоды", 0), ("Джем", 0)]
            )

            # Все 6 товаров
            products_data = [
                ("Шоколадный торт", 1, "День рождения", 3000, "2 кг", "uploads/cake1.jpg"),
                ("«Молочная девочка»", 2, "Детям", 2500, "1.5 кг", "uploads/cake2.jpg"),
                ("«Клубника - Ваниль»", 3, "Десерты", 2800, "1.5 кг", "uploads/cake3.jpg"),
                ("Бенто-торт", 3, "Десерты", 2000, "0.5 кг", "uploads/cake4.jpg"),
                ("Торт сникерс", 2, "Детям", 3200, "2 кг", "uploads/cake5.jpg"),
                ("Торт «Медовик»", 1, "День рождения", 2700, "1.5 кг", "uploads/cake6.jpg"),
            ]
            cur.executemany(
                "INSERT INTO products (name, category_id, description, base_price, weight, image_path) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                products_data
            )

            # Ингредиенты для всех товаров (id 1..6)
            cur.executemany(
                "INSERT INTO product_ingredients (product_id, ingredient_id, is_removable) "
                "VALUES (?, ?, ?)",
                [
                    (1, 1, 0), (1, 2, 0), (1, 3, 1), (1, 4, 1), (1, 6, 1),
                    (2, 1, 0), (2, 3, 0), (2, 5, 1),
                    (3, 1, 0), (3, 2, 1), (3, 5, 1),
                    (4, 1, 0), (4, 2, 1), (4, 3, 1),
                    (5, 1, 1), (5, 2, 1), (5, 5, 1),
                    (6, 1, 1), (6, 2, 1), (6, 3, 1), (6, 4, 1),
                ]
            )

            cur.execute(
                "INSERT INTO privacy_policy_versions (version, text) VALUES (?, ?)",
                ("1.0",
                 "Настоящая Политика конфиденциальности определяет порядок обработки "
                 "персональных данных пользователей сайта Sweet Cake.\n\n"
                 "1. Оператор: частный кондитер (указать ФИО/ИП).\n"
                 "2. Какие данные собираются: имя, телефон, email, фото, аллергены.\n"
                 "3. Цель: обработка заявок на изготовление кондитерских изделий.\n"
                 "4. Срок хранения: 1 год с момента выполнения заказа.\n"
                 "5. Права субъекта: отозвать согласие, запросить удаление.\n"
                 "6. Контакты оператора: указать email/телефон.")
            )

        conn.commit()


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("admin"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return wrapper


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXT


def log_history(application_id, old_status, new_status, comment="", admin_id=None):
    with get_db() as conn:
        conn.execute(
            """INSERT INTO application_history
               (application_id, admin_id, old_status, new_status, comment, changed_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (application_id, admin_id, old_status, new_status, comment,
             datetime.now().isoformat(timespec="seconds"))
        )
        conn.commit()


@app.route("/")
def index():
    with get_db() as conn:
        works = conn.execute("""
            SELECT p.id, p.name AS title, COALESCE(c.name, '') AS category,
                   COALESCE(p.image_path, 'uploads/cake1.jpg') AS img
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            WHERE p.is_active = 1
            ORDER BY p.id
        """).fetchall()
    return render_template("index.html", works=works)


@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/faq")
def faq():
    return render_template("faq.html")


@app.route("/add_question", methods=["POST"])
def add_question():
    name = request.form.get("name", "").strip()
    contact = request.form.get("contact", "").strip()
    question_text = request.form.get("question", "").strip()

    if not name or not contact or not question_text:
        flash("Пожалуйста, заполните все поля", "error")
        return redirect(url_for("faq"))

    now = datetime.now().isoformat(timespec="seconds")
    with get_db() as conn:
        conn.execute(
            "INSERT INTO questions (name, contact, question_text, created_at) VALUES (?, ?, ?, ?)",
            (name, contact, question_text, now)
        )
        conn.commit()

    flash("Ваш вопрос успешно отправлен! Мы свяжемся с вами.", "success")
    return redirect(url_for("faq"))


@app.route("/apply", methods=["GET", "POST"])
def apply():
    if request.method == "POST":
        name = request.form.get("customer_name", "").strip()
        contact = request.form.get("contact", "").strip()
        event_date = request.form.get("event_date", "").strip()
        category = request.form.get("category", "").strip()
        product_id = request.form.get("product_id", "").strip()

        errors = []
        if not name:
            errors.append("Укажите имя")
        if not contact:
            errors.append("Укажите контакт для связи")
        if not event_date:
            errors.append("Укажите желаемую дату")
        if not category:
            errors.append("Выберите категорию изделия")
        if not request.form.get("consent"):
            errors.append("Необходимо согласие на обработку персональных данных")

        image_path = None
        file = request.files.get("reference_image")
        if file and file.filename:
            if not allowed_file(file.filename):
                errors.append("Недопустимый формат изображения")
            else:
                safe = secure_filename(file.filename)
                stamp = datetime.now().strftime("%Y%m%d%H%M%S")
                filename = f"{stamp}_{safe}"
                file.save(os.path.join(UPLOAD_DIR, filename))
                image_path = filename

        if errors:
            for e in errors:
                flash(e, "error")
            with get_db() as conn:
                products = conn.execute(
                    "SELECT id, name, base_price FROM products WHERE is_active = 1"
                ).fetchall()
            return render_template("apply.html", form=request.form, products=products)

        now = datetime.now().isoformat(timespec="seconds")
        with get_db() as conn:
            cur = conn.execute(
                """INSERT INTO applications
                   (customer_name, contact, event_date, category, size_desc,
                    flavor, style_desc, reference_image, allergy_note,
                    budget_range, status, product_id,
                    consent_given, consent_at, consent_version,
                    created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    name, contact, event_date, category,
                    request.form.get("size_desc", "").strip(),
                    request.form.get("flavor", "").strip(),
                    request.form.get("style_desc", "").strip(),
                    image_path,
                    request.form.get("allergy_note", "").strip(),
                    request.form.get("budget_range", "").strip(),
                    "Новая", product_id or None,
                    1, now, "v1.0",
                    now, now,
                ),
            )
            app_id = cur.lastrowid

            removed = request.form.getlist("removed_ingredients")
            for ing_id in removed:
                conn.execute(
                    "INSERT OR IGNORE INTO application_removed_ingredients "
                    "(application_id, ingredient_id) VALUES (?, ?)",
                    (app_id, ing_id)
                )

            if image_path:
                conn.execute(
                    """INSERT INTO application_files
                       (application_id, filename, path, uploaded_at)
                       VALUES (?, ?, ?, ?)""",
                    (app_id, image_path, image_path, now)
                )

            conn.commit()

            conn.execute(
                """INSERT INTO application_history
                   (application_id, old_status, new_status, comment, changed_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (app_id, None, "Новая", "Заявка создана клиентом", now)
            )
            conn.commit()

        return render_template("success.html", name=name)

    with get_db() as conn:
        products = conn.execute(
            "SELECT id, name, base_price FROM products WHERE is_active = 1"
        ).fetchall()
    return render_template("apply.html", form={}, products=products)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "")
        password = request.form.get("password", "")
        with get_db() as conn:
            row = conn.execute(
                "SELECT * FROM admin_users WHERE username = ?", (username,)
            ).fetchone()
        if row and check_password_hash(row["password_hash"], password):
            session["admin"] = row["username"]
            return redirect(url_for("admin"))
        flash("Неверный логин или пароль", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/admin")
@login_required
def admin():
    status_filter = request.args.get("status", "")
    with get_db() as conn:
        if status_filter:
            rows = conn.execute(
                "SELECT * FROM applications WHERE status = ? ORDER BY event_date ASC",
                (status_filter,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM applications ORDER BY created_at DESC"
            ).fetchall()
        stats = conn.execute(
            "SELECT status, COUNT(*) as cnt FROM applications GROUP BY status"
        ).fetchall()
        questions = conn.execute(
            "SELECT * FROM questions ORDER BY created_at DESC"
        ).fetchall()

    return render_template(
        "admin.html", rows=rows, statuses=STATUSES,
        current_filter=status_filter, stats=stats,
        questions=questions
    )


@app.route("/admin/update/<int:app_id>", methods=["POST"])
@login_required
def update_application(app_id):
    status = request.form.get("status")
    quote = request.form.get("admin_quote", "").strip()
    note = request.form.get("admin_note", "").strip()
    if status not in STATUSES:
        abort(400)

    now = datetime.now().isoformat(timespec="seconds")
    with get_db() as conn:
        old_row = conn.execute(
            "SELECT status FROM applications WHERE id = ?", (app_id,)
        ).fetchone()
        old_status = old_row["status"] if old_row else None

        conn.execute(
            """UPDATE applications
               SET status = ?, admin_quote = ?, admin_note = ?, updated_at = ?
               WHERE id = ?""",
            (status, quote, note, now, app_id),
        )
        conn.commit()

    if old_status != status:
        log_history(app_id, old_status, status, note or "Смена статуса")

    flash("Заявка обновлена", "ok")
    return redirect(url_for("admin"))


@app.route("/admin/application/<int:app_id>")
@login_required
def admin_application(app_id):
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM applications WHERE id = ?", (app_id,)
        ).fetchone()
        if not row:
            abort(404)

        history = conn.execute(
            "SELECT * FROM application_history WHERE application_id = ? ORDER BY changed_at DESC",
            (app_id,)
        ).fetchall()

        removed = conn.execute(
            """SELECT i.name FROM application_removed_ingredients ari
               JOIN ingredients i ON i.id = ari.ingredient_id
               WHERE ari.application_id = ?""",
            (app_id,)
        ).fetchall()

        payments = conn.execute(
            "SELECT * FROM payments WHERE application_id = ? ORDER BY created_at DESC",
            (app_id,)
        ).fetchall()

        notifications = conn.execute(
            "SELECT * FROM notifications WHERE application_id = ? ORDER BY sent_at DESC",
            (app_id,)
        ).fetchall()

    return render_template(
        "admin_application.html",
        app=row, history=history, removed=removed,
        payments=payments, notifications=notifications,
        statuses=STATUSES
    )


@app.route("/admin/application/<int:app_id>/prepay", methods=["POST"])
@login_required
def admin_mark_prepay(app_id):
    amount = float(request.form.get("amount", 0) or 0)
    method = request.form.get("method", "").strip()
    now = datetime.now().isoformat(timespec="seconds")

    with get_db() as conn:
        conn.execute(
            """INSERT INTO payments
               (application_id, amount, type, method, status, paid_at, created_at)
               VALUES (?, ?, 'prepayment', ?, 'paid', ?, ?)""",
            (app_id, amount, method, now, now)
        )
        conn.execute(
            """UPDATE applications
               SET prepayment_status = 'paid',
                   prepayment_paid_at = ?,
                   prepayment_method = ?,
                   prepayment_amount = ?,
                   status = 'Подтверждена',
                   updated_at = ?
               WHERE id = ?""",
            (now, method, amount, now, app_id)
        )
        conn.commit()

    log_history(app_id, "Ожидает предоплаты", "Подтверждена", "Предоплата получена")
    flash("Предоплата отмечена", "ok")
    return redirect(url_for("admin_application", app_id=app_id))


@app.route("/admin/dashboard")
@login_required
def admin_dashboard():
    with get_db() as conn:
        total = conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
        by_status = conn.execute(
            "SELECT status, COUNT(*) FROM applications GROUP BY status"
        ).fetchall()
        by_cat = conn.execute(
            "SELECT COALESCE(category, 'Без категории'), COUNT(*) "
            "FROM applications GROUP BY category"
        ).fetchall()
        by_month = conn.execute(
            "SELECT substr(created_at, 1, 7) AS m, COUNT(*) "
            "FROM applications GROUP BY m ORDER BY m"
        ).fetchall()

    status_dict = {r[0]: r[1] for r in by_status}
    return render_template(
        "admin_dashboard.html",
        total=total,
        new_count=status_dict.get("Новая", 0),
        calc_count=status_dict.get("Рассчитана", 0),
        wait_count=status_dict.get("Ожидает предоплаты", 0),
        done_count=status_dict.get("Выполнена", 0),
        cat_labels=[r[0] for r in by_cat],
        cat_counts=[r[1] for r in by_cat],
        month_labels=[r[0] for r in by_month],
        month_counts=[r[1] for r in by_month],
    )


@app.route("/admin/export")
@login_required
def admin_export():
    with get_db() as conn:
        rows = conn.execute(
            """SELECT id, customer_name, contact, event_date, category,
                      status, total_price, prepayment_amount, created_at
               FROM applications ORDER BY id DESC"""
        ).fetchall()

    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(
        ["№", "Клиент", "Контакт", "Дата события", "Категория",
         "Статус", "Сумма", "Предоплата", "Создана"]
    )
    for r in rows:
        writer.writerow(list(r))
    output.seek(0)

    return send_file(
        io.BytesIO(output.getvalue().encode("utf-8-sig")),
        mimetype="text/csv",
        as_attachment=True,
        download_name="applications.csv"
    )


@app.route("/privacy")
def privacy():
    with get_db() as conn:
        row = conn.execute(
            "SELECT version, text FROM privacy_policy_versions "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if row:
        version, text = row["version"], row["text"]
    else:
        version = "1.0"
        text = (
            "Настоящая Политика конфиденциальности определяет порядок обработки "
            "персональных данных пользователей сайта Sweet Cake.\n\n"
            "1. Оператор: частный кондитер (указать ФИО/ИП).\n"
            "2. Какие данные собираются: имя, телефон, email, фото, аллергены.\n"
            "3. Цель: обработка заявок на изготовление кондитерских изделий.\n"
            "4. Срок хранения: 1 год с момента выполнения заказа.\n"
            "5. Права субъекта: отозвать согласие, запросить удаление.\n"
            "6. Контакты оператора: указать email/телефон."
        )
    return render_template("privacy.html", version=version, text=text)


@app.route("/api/product/<int:product_id>/ingredients")
def api_product_ingredients(product_id):
    with get_db() as conn:
        rows = conn.execute(
            """SELECT i.id, i.name, i.is_allergen, pi.is_removable, pi.is_default
               FROM ingredients i
               JOIN product_ingredients pi ON pi.ingredient_id = i.id
               WHERE pi.product_id = ?""",
            (product_id,)
        ).fetchall()

    data = [
        {
            "id": r["id"],
            "name": r["name"],
            "is_allergen": bool(r["is_allergen"]),
            "is_removable": bool(r["is_removable"]),
            "is_default": bool(r["is_default"]),
        }
        for r in rows
    ]
    return app.response_class(
        response=json.dumps(data, ensure_ascii=False),
        status=200,
        mimetype="application/json; charset=utf-8"
    )


@app.route("/uploads/<filename>")
@login_required
def uploaded_file(filename):
    return send_from_directory(UPLOAD_DIR, filename)


@app.errorhandler(404)
def not_found(e):
    return render_template("404.html"), 404


@app.errorhandler(500)
def server_error(e):
    return render_template("500.html"), 500


# ============================================================
# ЛИЧНЫЙ КАБИНЕТ КЛИЕНТА
# ============================================================
@app.route("/my-applications")
def my_applications():
    contact = request.args.get("contact", "").strip()
    apps = []
    if contact:
        with get_db() as conn:
            apps = conn.execute(
                """SELECT * FROM applications
                   WHERE contact LIKE ? OR customer_name LIKE ?
                   ORDER BY created_at DESC""",
                (f"%{contact}%", f"%{contact}%")
            ).fetchall()
    return render_template("my_applications.html", apps=apps, contact=contact)


# ============================================================
# ПРОВЕРКА ЗАНЯТОСТИ ДАТЫ
# ============================================================
@app.route("/api/check_date")
def check_date():
    date = request.args.get("date", "")
    if not date:
        return jsonify({"count": 0, "busy": False})
    with get_db() as conn:
        row = conn.execute(
            """SELECT COUNT(*) FROM applications
               WHERE event_date = ? AND status NOT IN ('Отменена', 'Выполнена')""",
            (date,)
        ).fetchone()
    count = row[0] if row else 0
    return jsonify({"count": count, "busy": count >= 2})


# ============================================================
# ОТЗЫВЫ
# ============================================================
@app.route("/reviews")
def reviews():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM reviews WHERE is_approved = 1 ORDER BY created_at DESC"
        ).fetchall()
    return render_template("reviews.html", reviews=rows)


@app.route("/add_review", methods=["POST"])
def add_review():
    name = request.form.get("name", "").strip()
    text = request.form.get("text", "").strip()
    rating = int(request.form.get("rating", 5))
    if not name or not text:
        flash("Заполните имя и текст отзыва", "error")
        return redirect(url_for("reviews"))
    now = datetime.now().isoformat(timespec="seconds")
    with get_db() as conn:
        conn.execute(
            """INSERT INTO reviews (name, text, rating, created_at)
               VALUES (?, ?, ?, ?)""",
            (name, text, rating, now)
        )
        conn.commit()
    flash("Спасибо за отзыв! Он появится после модерации.", "success")
    return redirect(url_for("reviews"))


@app.route("/admin/reviews")
@login_required
def admin_reviews():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM reviews ORDER BY created_at DESC"
        ).fetchall()
    return render_template("admin_reviews.html", reviews=rows)


@app.route("/admin/review/<int:review_id>/approve", methods=["POST"])
@login_required
def approve_review(review_id):
    with get_db() as conn:
        conn.execute("UPDATE reviews SET is_approved = 1 WHERE id = ?", (review_id,))
        conn.commit()
    flash("Отзыв одобрен", "ok")
    return redirect(url_for("admin_reviews"))


@app.route("/admin/review/<int:review_id>/delete", methods=["POST"])
@login_required
def delete_review(review_id):
    with get_db() as conn:
        conn.execute("DELETE FROM reviews WHERE id = ?", (review_id,))
        conn.commit()
    flash("Отзыв удалён", "ok")
    return redirect(url_for("admin_reviews"))


# ============================================================
# CRUD ПОРТФОЛИО
# ============================================================
@app.route("/admin/portfolio")
@login_required
def admin_portfolio():
    with get_db() as conn:
        items = conn.execute(
            "SELECT * FROM portfolio_items ORDER BY id DESC"
        ).fetchall()
    return render_template("admin_portfolio.html", items=items)


@app.route("/admin/portfolio/add", methods=["POST"])
@login_required
def admin_portfolio_add():
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    category_id = request.form.get("category_id") or None

    if not title:
        flash("Укажите название работы", "error")
        return redirect(url_for("admin_portfolio"))

    image_path = None
    file = request.files.get("image")
    if file and file.filename:
        if allowed_file(file.filename):
            safe = secure_filename(file.filename)
            stamp = datetime.now().strftime("%Y%m%d%H%M%S")
            filename = f"{stamp}_{safe}"
            file.save(os.path.join(UPLOAD_DIR, filename))
            image_path = filename
        else:
            flash("Недопустимый формат изображения", "error")
            return redirect(url_for("admin_portfolio"))

    now = datetime.now().isoformat(timespec="seconds")
    with get_db() as conn:
        conn.execute(
            """INSERT INTO portfolio_items
               (title, category_id, description, image_path, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (title, category_id, description, image_path, now)
        )
        conn.commit()

    flash("Работа добавлена", "ok")
    return redirect(url_for("admin_portfolio"))


@app.route("/admin/portfolio/<int:item_id>/delete", methods=["POST"])
@login_required
def admin_portfolio_delete(item_id):
    with get_db() as conn:
        conn.execute("DELETE FROM portfolio_items WHERE id = ?", (item_id,))
        conn.commit()
    flash("Работа удалена", "ok")
    return redirect(url_for("admin_portfolio"))


# ============================================================
# ЧЕК О ЗАКАЗЕ (PDF) — с кириллицей
# ============================================================
@app.route("/admin/application/<int:app_id>/receipt")
@login_required
def admin_receipt(app_id):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from io import BytesIO

    font_path = None
    for p in [
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\DejaVuSans.ttf",
        r"C:\Windows\Fonts\verdana.ttf",
    ]:
        if os.path.exists(p):
            font_path = p
            break

    if font_path:
        pdfmetrics.registerFont(TTFont("CyrFont", font_path))
        font_name = "CyrFont"
    else:
        font_name = "Helvetica"

    with get_db() as conn:
        app_row = conn.execute(
            "SELECT * FROM applications WHERE id = ?", (app_id,)
        ).fetchone()
        if not app_row:
            abort(404)
        payments = conn.execute(
            "SELECT * FROM payments WHERE application_id = ? ORDER BY created_at DESC",
            (app_id,)
        ).fetchall()

    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4

    c.setFont(font_name, 18)
    c.drawString(20 * mm, height - 25 * mm, "Sweet Cake — Чек о заказе")

    c.setFont(font_name, 11)
    y = height - 40 * mm
    lines = [
        f"Заявка №{app_row['id']}",
        f"Клиент: {app_row['customer_name']}",
        f"Контакт: {app_row['contact']}",
        f"Дата события: {app_row['event_date']}",
        f"Категория: {app_row['category']}",
        f"Статус: {app_row['status']}",
        f"Стоимость: {app_row['admin_quote'] or '—'} ₽",
        f"Предоплата: {app_row['prepayment_amount'] or '—'} ₽ ({app_row['prepayment_status']})",
        f"Создана: {app_row['created_at']}",
    ]
    for line in lines:
        c.drawString(20 * mm, y, line)
        y -= 7 * mm

    if payments:
        y -= 5 * mm
        c.setFont(font_name, 12)
        c.drawString(20 * mm, y, "Платежи:")
        y -= 7 * mm
        c.setFont(font_name, 10)
        for p in payments:
            c.drawString(
                20 * mm, y,
                f"{p['created_at']} — {p['amount']} ₽ ({p['type']}, {p['method'] or '—'})"
            )
            y -= 6 * mm

    c.showPage()
    c.save()
    buffer.seek(0)

    return send_file(
        buffer,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"receipt_{app_id}.pdf"
    )

init_db()

if __name__ == "__main__":
    app.run(debug=True)