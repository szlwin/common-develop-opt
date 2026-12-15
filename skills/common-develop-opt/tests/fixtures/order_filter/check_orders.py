import unittest
from orders import page

ROWS = [
    {"id": 1, "shop": "上海", "status": "已付款"},
    {"id": 2, "shop": "北京", "status": "已付款"},
    {"id": 3, "shop": "上海", "status": "待付款"},
    {"id": 4, "shop": "上海", "status": "已付款"},
    {"id": 5, "shop": "上海", "status": "已付款"},
]


class OrderTests(unittest.TestCase):
    def test_filter(self):
        self.assertEqual([1, 4], page(ROWS, "上海", "", "已付款", 1))
        self.assertEqual([1, 3], page(ROWS, "上海", "", "", 1))
        self.assertEqual([], page(ROWS, "上海", "", "已退款", 1))

    def test_toggle(self):
        self.assertEqual([1, 4], page(ROWS, "上海", "", "已付款", 2))
        self.assertEqual([1, 3], page(ROWS, "上海", "已付款", "", 2))
        self.assertEqual([1, 4], page(ROWS, "上海", "待付款", "已付款", 3))

    def test_page(self):
        self.assertEqual([5], page(ROWS, "上海", "已付款", "已付款", 2))
        self.assertEqual([3], page(ROWS, "上海", "已付款", "待付款", 2))


if __name__ == "__main__":
    unittest.main()
