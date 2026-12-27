from app.service.opt_out_handler import is_opt_out_message
from app.service.opt_out_store import OptOutStore


class OptOutService:

    def __init__(self, store=None):
        self.store = store or OptOutStore()

    def process_incoming_message(self, phone, message):
        if not is_opt_out_message(message):
            return False

        self.store.opt_out(phone)
        return True

    def can_send_message(self, phone):
        return not self.store.is_opted_out(phone)

    def get_customer_id(self, phone):
        return self.store.get_customer_id(phone)
