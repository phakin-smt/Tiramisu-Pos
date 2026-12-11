import os
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('POS_PIN', '2468')
os.environ.setdefault('SECRET_KEY', 'test-only-secret-key')

import database
import server


class PromotionTests(unittest.TestCase):
    def setUp(self):
        handle = tempfile.NamedTemporaryFile(suffix='.sqlite', delete=False)
        handle.close()
        self.db_path = Path(handle.name)
        self.original_sqlite_path = database.SQLITE_PATH
        database.SQLITE_PATH = self.db_path
        database.init_schema()
        self.client = server.app.test_client()
        self.client.post('/api/auth/login', json={'pin': '2468'})
        self.cake = self.product('CAKE')
        self.matcha = self.product('MATCHA')

    def tearDown(self):
        database.SQLITE_PATH = self.original_sqlite_path
        self.db_path.unlink(missing_ok=True)

    def product(self, code):
        return self.client.post('/api/products', json={'code': code, 'name': code.title(), 'category': 'Tiramisu', 'price': 69, 'cost': 20, 'stock': 20, 'minStock': 2}).get_json()['id']

    def form(self, **overrides):
        values = {'name': 'ระบายเค้ก', 'kind': 'price', 'productIds': [self.cake], 'price': 49, 'oneDay': True, 'startTime': None, 'endTime': None, 'active': True}
        values.update(overrides)
        return values

    def create(self, **overrides):
        response = self.client.post('/api/promotions', json=self.form(**overrides))
        self.assertEqual(response.status_code, 200, response.get_json())
        return response.get_json()

    def listed(self):
        return self.client.get('/api/promotions').get_json()['promotions']

    def run_sql(self, query, params=()):
        connection = database.connect_db()
        try:
            found = connection.execute(query, params).fetchall()
            connection.commit()
            return found
        finally:
            connection.close()

    def add_store(self):
        self.run_sql("INSERT INTO stores (code,name) VALUES ('second','Second')")
        return self.run_sql("SELECT id FROM stores WHERE code='second'")[0][0]

    def sell(self, key, **overrides):
        payload = {'items': [{'productId': self.cake, 'qty': 2}], 'paymentMethod': 'cash', 'customerType': 'walkin', 'discount': 40}
        payload.update(overrides)
        return self.client.post('/api/orders', headers={'Idempotency-Key': key}, json=payload)

    def test_a_new_shop_has_no_promotions(self):
        body = self.client.get('/api/promotions').get_json()
        self.assertEqual(body['promotions'], [])
        self.assertEqual(body['storeId'], 1)

    def test_a_promotion_is_listed_the_way_it_was_saved(self):
        saved = self.create(kind='bundle', quantity=2, price=99.5, productIds=[self.matcha, self.cake, self.cake], startTime='17:00', endTime='20:30')
        self.assertEqual(self.listed(), [saved])
        self.assertEqual(saved['productIds'], sorted([self.cake, self.matcha]))
        self.assertEqual((saved['quantity'], saved['price']), (2, 99.5))
        self.assertEqual((saved['startTime'], saved['endTime']), ('17:00', '20:30'))
        self.assertTrue(saved['active'])
        self.assertEqual(saved['activeOn'], server.bangkok_today().isoformat())

    def test_a_promotion_can_be_saved_without_switching_it_on(self):
        saved = self.create(active=False)
        self.assertFalse(saved['active'])
        self.assertIsNone(saved['activeOn'])

    def test_a_form_that_makes_no_sense_is_refused(self):
        cases = [
            {'name': '  '}, {'name': 'x' * 61}, {'kind': 'free'}, {'productIds': []}, {'productIds': ['1']}, {'productIds': [True]},
            {'price': 0}, {'price': 0.001}, {'price': -1}, {'price': 'abc'}, {'price': None}, {'price': True}, {'price': 'NaN'}, {'price': 1e30},
            {'kind': 'bundle'}, {'kind': 'bundle', 'quantity': 1}, {'kind': 'bundle', 'quantity': 21}, {'kind': 'bundle', 'quantity': 2.5},
            {'startTime': '24:00'}, {'endTime': '5pm'}, {'startTime': 17}, {'startTime': '18:00', 'endTime': '17:00'}, {'startTime': '18:00', 'endTime': '18:00'},
            {'oneDay': 'yes'}, {'active': 'yes'},
        ]
        for case in cases:
            with self.subTest(case=case):
                response = self.client.post('/api/promotions', json=self.form(**case))
                self.assertEqual(response.status_code, 400, case)
                self.assertIn('error', response.get_json())
        self.assertEqual(self.listed(), [])

    def test_a_menu_that_does_not_exist_is_refused(self):
        self.assertEqual(self.client.post('/api/promotions', json=self.form(productIds=[self.cake, 999])).status_code, 404)
        self.assertEqual(self.listed(), [])

    def test_switching_off_and_on_again(self):
        saved = self.create()
        off = self.client.patch(f"/api/promotions/{saved['id']}/active", json={'active': False}).get_json()
        self.assertFalse(off['active'])
        on = self.client.patch(f"/api/promotions/{saved['id']}/active", json={'active': True}).get_json()
        self.assertTrue(on['active'])
        self.assertEqual(self.client.patch(f"/api/promotions/{saved['id']}/active", json={'active': 1}).status_code, 400)

    def test_a_one_day_promotion_ends_by_itself_and_can_be_used_again(self):
        with patch.object(server, 'bangkok_today', return_value=date(2026, 12, 11)):
            saved = self.create()
        with patch.object(server, 'bangkok_today', return_value=date(2026, 12, 12)):
            self.assertFalse(self.listed()[0]['active'])
            again = self.client.patch(f"/api/promotions/{saved['id']}/active", json={'active': True}).get_json()
            self.assertEqual((again['active'], again['activeOn']), (True, '2026-12-12'))

    def test_one_left_on_until_switched_off_survives_midnight(self):
        with patch.object(server, 'bangkok_today', return_value=date(2026, 12, 11)):
            self.create(oneDay=False)
        with patch.object(server, 'bangkok_today', return_value=date(2026, 12, 12)):
            listed = self.listed()[0]
            self.assertTrue(listed['active'])
            self.assertIsNone(listed['activeOn'])

    def test_editing_keeps_a_running_promotion_running(self):
        saved = self.create()
        edited = self.client.put(f"/api/promotions/{saved['id']}", json=self.form(price=39, productIds=[self.matcha])).get_json()
        self.assertEqual((edited['price'], edited['productIds'], edited['active']), (39, [self.matcha], True))

    def test_editing_one_that_ran_out_does_not_start_it_again(self):
        with patch.object(server, 'bangkok_today', return_value=date(2026, 12, 11)):
            saved = self.create()
        with patch.object(server, 'bangkok_today', return_value=date(2026, 12, 12)):
            edited = self.client.put(f"/api/promotions/{saved['id']}", json=self.form(oneDay=False)).get_json()
            self.assertFalse(edited['active'])

    def test_deleting_takes_it_off_the_list(self):
        saved = self.create()
        self.assertEqual(self.client.delete(f"/api/promotions/{saved['id']}").status_code, 200)
        self.assertEqual(self.listed(), [])
        self.assertEqual(self.client.delete(f"/api/promotions/{saved['id']}").status_code, 404)

    def test_another_shop_neither_sees_nor_touches_it(self):
        saved = self.create()
        second = self.add_store()
        self.client.post('/api/auth/select-store', json={'storeId': second})
        self.assertEqual(self.listed(), [])
        path = f"/api/promotions/{saved['id']}"
        self.assertEqual(self.client.put(path, json=self.form()).status_code, 404)
        self.assertEqual(self.client.patch(path + '/active', json={'active': False}).status_code, 404)
        self.assertEqual(self.client.delete(path).status_code, 404)
        # Nor can it discount this shop's menus.
        self.assertEqual(self.client.post('/api/promotions', json=self.form()).status_code, 404)
        self.client.post('/api/auth/select-store', json={'storeId': 1})
        self.assertTrue(self.listed()[0]['active'])

    def test_signing_in_is_required(self):
        self.assertEqual(server.app.test_client().get('/api/promotions').status_code, 401)

    def test_a_sale_counts_towards_the_promotion_that_discounted_it(self):
        saved = self.create()
        response = self.sell('promo-sale', promotions=[{'promotionId': saved['id'], 'quantity': 2, 'discount': 40}])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()['total'], 98)
        listed = self.listed()[0]
        self.assertEqual((listed['soldQty'], listed['discountTotal']), (2, 40))

    def test_sending_the_same_sale_twice_counts_once(self):
        saved = self.create()
        for _ in range(2):
            self.sell('promo-twice', promotions=[{'promotionId': saved['id'], 'quantity': 2, 'discount': 40}])
        self.assertEqual(self.listed()[0]['soldQty'], 2)

    def test_a_cancelled_sale_stops_counting(self):
        saved = self.create()
        self.sell('promo-cancel', promotions=[{'promotionId': saved['id'], 'quantity': 2, 'discount': 40}])
        order_id = self.run_sql('SELECT id FROM orders')[0][0]
        self.client.post(f'/api/orders/{order_id}/cancel')
        self.assertEqual(self.listed()[0]['soldQty'], 0)

    def test_a_sale_is_recorded_even_when_its_promotion_details_are_wrong(self):
        saved = self.create()
        good = {'promotionId': saved['id'], 'quantity': 2, 'discount': 40}
        cases = ['nonsense', [None], [{}], [{**good, 'promotionId': 999}], [{**good, 'promotionId': 2 ** 70}], [{**good, 'quantity': 0}],
                 [{**good, 'discount': -1}], [{**good, 'discount': 41}], [{**good, 'discount': 'x'}]]
        for index, case in enumerate(cases):
            with self.subTest(case=case):
                self.assertEqual(self.sell(f'bad-{index}', promotions=case, items=[{'productId': self.cake, 'qty': 1}]).status_code, 200)
        self.assertEqual(self.listed()[0]['soldQty'], 0)

    def test_an_offline_sale_still_counts_after_the_promotion_was_deleted(self):
        saved = self.create()
        self.client.delete(f"/api/promotions/{saved['id']}")
        self.assertEqual(self.sell('late', promotions=[{'promotionId': saved['id'], 'quantity': 2, 'discount': 40}]).status_code, 200)
        self.assertEqual(self.run_sql('SELECT quantity FROM order_promotions')[0][0], 2)

    def test_deleting_an_unsold_menu_takes_it_out_of_the_promotion(self):
        saved = self.create(productIds=[self.cake, self.matcha])
        response = self.client.delete(f'/api/products/{self.matcha}')
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(self.listed()[0]['productIds'], [self.cake])
        self.assertEqual(saved['productIds'], [self.cake, self.matcha])


if __name__ == '__main__':
    unittest.main()
