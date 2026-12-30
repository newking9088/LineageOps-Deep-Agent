import unittest

import lineageops


class PackageTests(unittest.TestCase):
    def test_package_imports(self):
        self.assertTrue(lineageops.__doc__)
