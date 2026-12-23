"""Fatura uygulamasının testleri. Çalıştırmak için: python -m unittest test"""
import io
import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest import mock

import app as invoice_app


class InvoiceUploadTest(unittest.TestCase):
    """Dosyaları gerçek yükleme adresinden, geçici bir klasör ve veritabanıyla dener."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root)
        self.uploads = os.path.join(self.root, 'uploads')
        os.makedirs(self.uploads)
        self.db_path = os.path.join(self.root, 'invoices.db')

        for patcher in (
            mock.patch.object(invoice_app, 'DB_PATH', self.db_path),
            mock.patch.dict(invoice_app.app.config, {'UPLOAD_FOLDER': self.uploads}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        invoice_app.init_db()
        self.client = invoice_app.app.test_client()

    def upload(self, content, filename='fatura.txt'):
        """Dosyayı yükler ve HTTP yanıtını döndürür."""
        if isinstance(content, str):
            content = content.encode('utf-8')
        return self.client.post('/', data={'file': (io.BytesIO(content), filename)})

    def saved_invoice(self):
        """Son kaydedilen faturayı döndürür."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute('SELECT * FROM invoices ORDER BY id DESC LIMIT 1').fetchone()
        conn.close()
        return row

    def files_outside_uploads(self):
        """uploads klasörü dışında kalan dosyaları (veritabanı hariç) listeler."""
        return [
            os.path.join(folder, name)
            for folder, _, names in os.walk(self.root)
            for name in names
            if folder != self.uploads and name != 'invoices.db'
        ]

    def test_txt_upload(self):
        """TXT fatura yüklenir ve bütün alanları okunur."""
        response = self.upload(
            'Fatura No: F-001\nTarih: 23.12.2026\n'
            'Brüt: 1.200,00\nKDV: 200,00\nNet: 1.000,00\n'
        )
        self.assertEqual(response.status_code, 302)
        row = self.saved_invoice()
        self.assertEqual(row['invoice_number'], 'F-001')
        self.assertEqual(row['date'], '2026-12-23')
        self.assertEqual((row['gross'], row['vat'], row['net']), (1200.0, 200.0, 1000.0))

    def test_txt_encodings(self):
        """Windows'ta kaydedilmiş Türkçe TXT dosyaları da okunur."""
        for encoding in ('utf-8', 'utf-8-sig', 'cp1254'):
            with self.subTest(encoding=encoding):
                response = self.upload('Brüt: 1.200,00\n'.encode(encoding))
                self.assertEqual(response.status_code, 302)
                self.assertEqual(self.saved_invoice()['gross'], 1200.0)

    def test_pdf_still_uses_pdf_reader(self):
        """PDF dosyaları PDF okuyucusuyla açılmaya devam eder."""
        with mock.patch.object(invoice_app, 'extract_text', return_value='Net: 10,00') as reader:
            response = self.upload(b'%PDF-1.4', 'fatura.PDF')
        self.assertEqual(response.status_code, 302)
        reader.assert_called_once()
        self.assertEqual(self.saved_invoice()['net'], 10.0)

    def test_filename_cannot_escape_uploads(self):
        """Hazırlanmış dosya adları uploads klasörünün dışına yazamaz."""
        names = (
            '../kacak.txt',
            '../../kacak.txt',
            os.path.join(self.root, 'mutlak.txt'),
            '..\\kacak.txt',
            '../.txt',
        )
        for name in names:
            with self.subTest(filename=name):
                response = self.upload('Net: 10,00', name)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(self.files_outside_uploads(), [])
                saved = self.saved_invoice()['filename']
                self.assertIn(saved, os.listdir(self.uploads))
                self.assertTrue(saved.endswith('.txt'))


class ParseInvoiceTest(unittest.TestCase):
    """Metinden tutar okumayı, dosya okumadan bağımsız olarak dener."""

    def parse(self, text):
        """Verilen metni PDF'ten okunmuş gibi ayrıştırır."""
        with mock.patch.object(invoice_app, 'extract_text', return_value=text):
            return invoice_app.parse_invoice('fatura.pdf')

    def test_vat_with_rate(self):
        """KDV oranı yazılı satırda oran değil tutar okunur."""
        cases = {
            'KDV %20: 200,00': 200.0,
            'KDV (%20): 200,00': 200.0,
            'KDV % 20 200,00': 200.0,
            'KDV %8,5: 85,00': 85.0,
            'KDV: 200,00': 200.0,
            'KDV %20': None,
            'KDV %20:': None,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.parse(text)[3], expected)

    def test_amount_formats(self):
        """Nokta ve virgül, ondalık ya da binlik ayırıcı olarak doğru yorumlanır."""
        cases = {
            '1200.50': 1200.5,
            '1200,50': 1200.5,
            '1.200,50': 1200.5,
            '1,200.50': 1200.5,
            '1.200': 1200.0,
            '1.200.000': 1200000.0,
            '1.200.000,75': 1200000.75,
            '1200': 1200.0,
            '1200,50.': 1200.5,
            ',': None,
        }
        for text, expected in cases.items():
            with self.subTest(amount=text):
                self.assertEqual(self.parse(f'Net: {text}')[4], expected)


if __name__ == '__main__':
    unittest.main()
