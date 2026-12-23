"""Fatura yükleme, okuma ve Excel'e aktarma uygulaması."""
import os
import re
import sqlite3
from datetime import datetime

from flask import Flask, render_template, request, redirect, url_for, send_file, flash
import pandas as pd
from pdfminer.high_level import extract_text
from werkzeug.utils import secure_filename

# configuration
UPLOAD_FOLDER = 'uploads'
DB_PATH = 'invoices.db'
ALLOWED_EXTENSIONS = {'pdf', 'txt'}

app = Flask(__name__)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.secret_key = 'supersecretkey'


def init_db():
    """Fatura tablosunu yoksa oluşturur."""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        '''CREATE TABLE IF NOT EXISTS invoices (
               id INTEGER PRIMARY KEY AUTOINCREMENT,
               filename TEXT,
               invoice_number TEXT,
               date TEXT,
               gross REAL,
               vat REAL,
               net REAL
           )'''
    )
    conn.commit()
    conn.close()


def allowed_file(filename):
    """Dosya uzantısının desteklenip desteklenmediğini söyler."""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def safe_upload_name(filename):
    """Yalnızca uploads klasörünün içine yazabilecek bir dosya adı döndürür."""
    stem, extension = filename.rsplit('.', 1)
    # secure_filename yalnızca ASCII bırakır; geriye bir şey kalmazsa 'fatura' kullanılır
    return f"{secure_filename(stem) or 'fatura'}.{extension.lower()}"


def read_text(filepath):
    """Faturanın metnini okur: TXT doğrudan, PDF ise pdfminer ile."""
    if not filepath.lower().endswith('.txt'):
        return extract_text(filepath)
    with open(filepath, 'rb') as txt_file:
        content = txt_file.read()
    try:
        return content.decode('utf-8-sig')
    except UnicodeDecodeError:
        # Windows'ta "ANSI" olarak kaydedilmiş Türkçe dosyalar
        return content.decode('cp1254', errors='replace')


def to_number(raw):
    """'1.200,50', '1200.50' veya '1.200' gibi bir tutarı sayıya çevirir."""
    raw = raw.strip('.,')
    if not raw:
        return None
    if '.' in raw and ',' in raw:
        # iki ayırıcı da varsa sonda olan ondalık ayırıcıdır
        decimal = max('.,', key=raw.rfind)
    elif raw.count(',') == 1:
        decimal = ','
    elif raw.count('.') == 1 and not re.fullmatch(r'\d{1,3}\.\d{3}', raw):
        decimal = '.'
    else:
        # '1.200' ve '1.200.000': nokta binlik ayırıcıdır
        decimal = None

    if decimal is None:
        return float(re.sub(r'[.,]', '', raw))
    whole, _, fraction = raw.rpartition(decimal)
    return float(re.sub(r'[.,]', '', whole) + '.' + fraction)


def parse_invoice(filepath):
    """Faturadan numara, tarih, brüt, KDV ve net tutarı okur."""
    text = read_text(filepath)
    invoice_number = re.search(r"Fatura\s*No\s*[:\-]?\s*(\S+)", text)
    invoice_number = invoice_number.group(1) if invoice_number else None

    date_match = re.search(r"Tarih\s*[:\-]?\s*(\d{1,2}[./]\d{1,2}[./]\d{2,4})", text)
    date = None
    if date_match:
        try:
            date = datetime.strptime(date_match.group(1), '%d.%m.%Y').date().isoformat()
        except ValueError:
            try:
                date = datetime.strptime(date_match.group(1), '%d/%m/%Y').date().isoformat()
            except ValueError:
                date = date_match.group(1)

    def parse_amount(label):
        match = re.search(fr"{label}\s*[:\-]?\s*([0-9.,]+)", text)
        return to_number(match.group(1)) if match else None

    gross = parse_amount('Br[uü]t')
    # 'KDV %20: 200,00' satırında oranı atla; oranın kendisi tutar sayılmasın
    vat = parse_amount(r'KDV(?:\s*\(?\s*%\s*\d+(?:[.,]\d+)?(?!\d|[.,]\d)\s*\)?)?')
    net = parse_amount('Net')

    return invoice_number, date, gross, vat, net


@app.route('/', methods=['GET', 'POST'])
def index():
    """Faturaları listeler ve yeni fatura yükler."""
    if request.method == 'POST':
        file = request.files.get('file')
        if not file or file.filename == '':
            flash('Dosya seçilmedi')
            return redirect(request.url)
        if not allowed_file(file.filename):
            flash('Sadece PDF veya TXT dosyaları desteklenir')
            return redirect(request.url)
        filename = safe_upload_name(file.filename)
        filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
        file.save(filepath)
        invoice_number, date, gross, vat, net = parse_invoice(filepath)
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute(
            'INSERT INTO invoices (filename, invoice_number, date, gross, vat, net) '
            'VALUES (?,?,?,?,?,?)',
            (filename, invoice_number, date, gross, vat, net),
        )
        conn.commit()
        conn.close()
        flash('Fatura yüklendi')
        return redirect(url_for('index'))
    # display invoices
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query('SELECT * FROM invoices', conn)
    conn.close()
    invoices = df.to_dict('records')
    return render_template('index.html', invoices=invoices)


@app.route('/export')
def export_excel():
    """Faturaları Excel dosyası olarak indirir."""
    conn = sqlite3.connect(DB_PATH)
    df = pd.read_sql_query('SELECT invoice_number, date, gross, vat, net FROM invoices', conn)
    conn.close()
    output_path = 'invoice_summary.xlsx'
    df.to_excel(output_path, index=False)
    return send_file(output_path, as_attachment=True)


if __name__ == '__main__':
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    init_db()
    app.run(debug=True)
