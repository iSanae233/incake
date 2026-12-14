"""No scale inference for canonical journal digests."""
class DisplayContext:
    def format(self, number, currency=None):
        return format(number, "f")
