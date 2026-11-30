SESSION_KEY = 'cart'

ACCOUNT_TYPES = ('primaria', 'secundaria')
CONSOLES = ('ps5', 'ps4')
ITEM_TYPES = ('juego', 'combo', 'plan', 'gift')


class Cart:
    """Carrito de compras vivo en la sesión de Django.

    Cada línea es un dict {"type": "juego"|"combo"|"plan"|"gift", "id": int,
    "qty": int, "acc": "primaria"|"secundaria"|"", "cons": "ps5"|"ps4"|""}. El
    tipo de cuenta (`acc`) y la consola (`cons`, solo juegos PS4 y PS4/PS5) se
    eligen por producto — dos líneas del mismo juego con distinta cuenta o
    consola son productos distintos. Agregar un producto ya presente (mismo
    tipo, id, cuenta y consola) suma a su `qty`.
    """

    def __init__(self, request):
        self.session = request.session
        cart = self.session.get(SESSION_KEY)
        if cart is None:
            cart = []
        # carritos guardados antes del rediseño no tenían cuenta por línea:
        # heredan el modo de precio global que tenía la sesión en ese momento.
        legacy_acc = 'secundaria' if self.session.get('price_mode') == 'Secundaria' else 'primaria'
        for line in cart:
            line.setdefault('qty', 1)
            if 'acc' not in line:
                line['acc'] = legacy_acc if line.get('type') in ('juego', 'combo') else ''
            line.setdefault('cons', '')
        self.session[SESSION_KEY] = cart
        self.items = cart

    def _find(self, item_type, item_id, acc, cons=''):
        item_id = int(item_id)
        for line in self.items:
            if (line['type'] == item_type and line['id'] == item_id and line.get('acc', '') == acc
                    and line.get('cons', '') == cons):
                return line
        return None

    def add(self, item_type, item_id, qty=1, acc='', cons=''):
        if item_type not in ('juego', 'combo'):
            acc = ''
        elif acc not in ACCOUNT_TYPES:
            acc = 'primaria'
        if item_type != 'juego' or cons not in CONSOLES:
            cons = ''
        line = self._find(item_type, item_id, acc, cons)
        if line:
            line['qty'] += qty
        else:
            self.items.append({'type': item_type, 'id': int(item_id), 'qty': qty, 'acc': acc, 'cons': cons})
        self.save()

    def set_qty(self, index, qty):
        if 0 <= index < len(self.items):
            if qty <= 0:
                self.items.pop(index)
            else:
                self.items[index]['qty'] = qty
            self.save()

    def remove(self, index):
        if 0 <= index < len(self.items):
            self.items.pop(index)
            self.save()

    def clear(self):
        self.items = []
        self.save()

    def save(self):
        self.session[SESSION_KEY] = self.items
        self.session.modified = True

    def __iter__(self):
        return iter(self.items)

    def __len__(self):
        return sum(line.get('qty', 1) for line in self.items)
