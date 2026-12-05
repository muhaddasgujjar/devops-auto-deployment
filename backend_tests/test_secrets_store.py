"""Encryption of project secrets and the configuration of its keys. No database needed."""
import unittest

from backend.secrets_store import SecretBox, SecretUnreadable, check_config, new_key

KEY_A, KEY_B = new_key(), new_key()


def row(box, row_id='r1', project='shop-api', name='DATABASE_URL', value='postgres://u:p@db/x'):
    key_id, nonce, ciphertext = box.seal(row_id, project, name, value)
    return {'id': row_id, 'project': project, 'name': name, 'key_id': key_id, 'nonce': nonce, 'ciphertext': ciphertext}


class SecretBoxTests(unittest.TestCase):
    def setUp(self):
        self.box = SecretBox({'active': 'a', 'keys': {'a': KEY_A}})

    def test_round_trip_and_ciphertext_hides_the_value(self):
        sealed = row(self.box, value='hunter2-hunter2')
        self.assertNotIn(b'hunter2', sealed['ciphertext'])
        self.assertEqual(self.box.open(sealed), 'hunter2-hunter2')
        self.assertNotEqual(row(self.box)['nonce'], row(self.box)['nonce'], 'every value gets a fresh nonce')

    def test_ciphertext_is_bound_to_its_row_project_and_name(self):
        sealed = row(self.box)
        for change in ({'project': 'other-app'}, {'name': 'OTHER'}, {'id': 'r2'}):
            with self.assertRaises(SecretUnreadable):
                self.box.open({**sealed, **change})
        tampered = bytearray(sealed['ciphertext']); tampered[0] ^= 1
        with self.assertRaises(SecretUnreadable):
            self.box.open({**sealed, 'ciphertext': bytes(tampered)})

    def test_key_rotation_keeps_old_values_readable(self):
        old = row(self.box)
        rotated = SecretBox({'active': 'b', 'keys': {'a': KEY_A, 'b': KEY_B}})
        self.assertEqual(rotated.open(old), 'postgres://u:p@db/x')
        self.assertEqual(row(rotated)['key_id'], 'b', 'new values use the active key')
        with self.assertRaisesRegex(SecretUnreadable, 'no longer configured'):
            SecretBox({'active': 'b', 'keys': {'b': KEY_B}}).open(old)

    def test_configuration_is_checked(self):
        for bad in ({'active': 'a', 'keys': {}}, {'active': 'x', 'keys': {'a': KEY_A}}, {'active': 'a', 'keys': {'a': 'c2hvcnQ='}},
                    {'active': 'A!', 'keys': {'A!': KEY_A}}, {'active': 'a', 'keys': {'a': 'not base64!'}}, {'keys': {'a': KEY_A}}):
            with self.assertRaises(ValueError, msg=bad):
                check_config(bad)
        check_config({'active': 'a', 'keys': {'a': KEY_A}})


if __name__ == '__main__':
    unittest.main()
