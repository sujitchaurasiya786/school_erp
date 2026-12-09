import csv
from decimal import Decimal
from io import BytesIO
from itertools import chain
from zipfile import ZIP_DEFLATED, ZipFile
from xml.sax.saxutils import escape

from django.http import FileResponse, StreamingHttpResponse


class CsvStream:
    def write(self, value):
        return value


def _csv_safe(value):
    if isinstance(value, str) and (value.startswith(('\t', '\r', '\n')) or value.lstrip().startswith(('=', '+', '-', '@'))):
        return "'" + value
    return value


def csv_download(headers, rows, filename):
    writer = csv.writer(CsvStream())

    def content():
        yield '\ufeff'
        yield writer.writerow(headers)
        for row in rows:
            yield writer.writerow(_csv_safe(value) for value in row)

    response = StreamingHttpResponse(content(), content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{filename}.csv"'
    return response


SPREADSHEET = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
DOCUMENT_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PACKAGE_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
CONTENT_TYPES = 'http://schemas.openxmlformats.org/package/2006/content-types'


def _cell(value):
    if value is None:
        return '<c/>'
    if isinstance(value, (int, Decimal)):
        return f'<c><v>{value}</v></c>'
    text = ''.join(
        char for char in str(value) if char in '\t\n\r' or '\u0020' <= char <= '\ud7ff'
        or '\ue000' <= char <= '\ufffd' or char >= '\U00010000'
    )
    # Inline strings preserve leading zeroes and never become spreadsheet formulas.
    return f'<c t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>'


def xlsx_download(headers, rows, filename, sheet_name):
    data = BytesIO()
    with ZipFile(data, 'w', compression=ZIP_DEFLATED) as workbook:
        workbook.writestr('[Content_Types].xml', f'''<Types xmlns="{CONTENT_TYPES}">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>''')
        workbook.writestr('_rels/.rels', f'''<Relationships xmlns="{PACKAGE_REL}">
<Relationship Id="rId1" Type="{DOCUMENT_REL}/officeDocument" Target="xl/workbook.xml"/>
</Relationships>''')
        workbook.writestr('xl/workbook.xml', f'''<workbook xmlns="{SPREADSHEET}" xmlns:r="{DOCUMENT_REL}">
<sheets><sheet name="{sheet_name}" sheetId="1" r:id="rId1"/></sheets></workbook>''')
        workbook.writestr('xl/_rels/workbook.xml.rels', f'''<Relationships xmlns="{PACKAGE_REL}">
<Relationship Id="rId1" Type="{DOCUMENT_REL}/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>''')
        with workbook.open('xl/worksheets/sheet1.xml', 'w') as sheet:
            sheet.write(f'<worksheet xmlns="{SPREADSHEET}"><sheetData>'.encode())
            for row in chain((headers,), rows):
                sheet.write(f'<row>{"".join(_cell(value) for value in row)}</row>'.encode())
            sheet.write(b'</sheetData></worksheet>')
    data.seek(0)
    return FileResponse(
        data, as_attachment=True, filename=f'{filename}.xlsx',
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )
