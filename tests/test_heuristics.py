import unittest

from dealer_inquiry.heuristics import (
    classify_field,
    find_confirmation,
    find_error,
    looks_like_captcha,
    looks_like_thank_you_url,
    same_site,
    score_inventory_anchor,
    score_submit_button,
    score_vehicle_anchor,
)


class InventoryScoring(unittest.TestCase):
    def test_new_inventory_text_wins(self):
        self.assertGreaterEqual(
            score_inventory_anchor("New Inventory", "https://dealer.com/new-inventory", in_nav=True),
            13,
        )

    def test_used_is_penalized(self):
        used = score_inventory_anchor("Used Inventory", "https://dealer.com/used-inventory", in_nav=True)
        new = score_inventory_anchor("New Inventory", "https://dealer.com/new-inventory", in_nav=True)
        self.assertGreater(new, used)
        self.assertLess(used, 4)

    def test_generic_inventory_is_mid(self):
        score = score_inventory_anchor("Inventory", "https://dealer.com/inventory", in_nav=True)
        self.assertGreaterEqual(score, 1)
        self.assertLess(score, 10)

    def test_service_link_is_not_inventory(self):
        self.assertLess(score_inventory_anchor("Service", "https://dealer.com/service", in_nav=True), 1)


class VehicleScoring(unittest.TestCase):
    def test_vehicle_detail_url(self):
        self.assertGreaterEqual(
            score_vehicle_anchor("View Details", "https://dealer.com/vehicle/2026-ford-f150", in_card=True),
            10,
        )

    def test_vin_query(self):
        self.assertGreaterEqual(
            score_vehicle_anchor("", "https://dealer.com/vdp?vin=1FTFW1E50PFA12345"), 6
        )

    def test_finance_link_is_penalized(self):
        self.assertLess(
            score_vehicle_anchor("Finance", "https://dealer.com/finance/vehicle-loan"),
            5,
        )


class FieldClassification(unittest.TestCase):
    def classify(self, **kwargs):
        base = dict(tag="input", input_type="text", name="", element_id="", placeholder="", aria="", label="")
        base.update(kwargs)
        return classify_field(
            base["tag"], base["input_type"], base["name"], base["element_id"],
            base["placeholder"], base["aria"], base["label"],
        )

    def test_email_by_type(self):
        self.assertEqual(self.classify(input_type="email"), "email")

    def test_email_by_name(self):
        self.assertEqual(self.classify(name="contact_email"), "email")

    def test_first_and_last(self):
        self.assertEqual(self.classify(name="firstName"), "first_name")
        self.assertEqual(self.classify(name="last_name"), "last_name")

    def test_full_name(self):
        self.assertEqual(self.classify(name="fullName"), "full_name")

    def test_phone(self):
        self.assertEqual(self.classify(name="phoneNumber"), "phone")

    def test_textarea_is_message(self):
        self.assertEqual(self.classify(tag="textarea", name="comments"), "message")

    def test_search_is_ignored(self):
        self.assertIsNone(self.classify(input_type="search", name="q"))

    def test_dealer_name_is_not_customer_name(self):
        self.assertIsNone(self.classify(name="dealerName"))


class OutcomeDetection(unittest.TestCase):
    def test_confirmation(self):
        self.assertIsNotNone(find_confirmation("Thank you! We received your inquiry."))
        self.assertIsNotNone(find_confirmation("Your request has been submitted."))

    def test_no_false_confirmation(self):
        self.assertIsNone(find_confirmation("Welcome to our website. Browse inventory."))

    def test_error(self):
        self.assertIsNotNone(find_error("Please enter a valid email address."))

    def test_thank_you_url(self):
        self.assertTrue(looks_like_thank_you_url("https://dealer.com/thank-you"))
        self.assertTrue(looks_like_thank_you_url("https://dealer.com/inquiry?status=success"))
        self.assertFalse(looks_like_thank_you_url("https://dealer.com/new-inventory"))

    def test_captcha(self):
        self.assertTrue(looks_like_captcha("Please verify you are human"))
        self.assertTrue(looks_like_captcha("", ["https://www.google.com/recaptcha/api2/anchor"]))
        self.assertFalse(looks_like_captcha("Thank you for your inquiry"))


class SiteComparison(unittest.TestCase):
    def test_same_site(self):
        self.assertTrue(same_site("https://www.dealer.com/a", "https://dealer.com/b"))
        self.assertTrue(same_site("https://shop.dealer.com", "https://www.dealer.com"))
        self.assertFalse(same_site("https://dealer.com", "https://example.com"))


class SubmitScoring(unittest.TestCase):
    def test_submit_beats_cancel(self):
        submit = score_submit_button("Submit", "", "", "submit", True)
        cancel = score_submit_button("Cancel", "", "", "button", True)
        self.assertGreater(submit, cancel)


if __name__ == "__main__":
    unittest.main()
