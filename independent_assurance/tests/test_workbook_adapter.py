import unittest
from io import BytesIO
from zipfile import ZipFile
from independent_assurance.workbook_adapter import read_rows
class WorkbookTests(unittest.TestCase):
    def test_unsupported_layout(self):
        b=BytesIO()
        with ZipFile(b,"w") as z:
            z.writestr("xl/workbook.xml",'<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets><sheet name="Other"/></sheets></workbook>')
        with self.assertRaises(ValueError): list(read_rows(b.getvalue()))
