/*
 * Today's price, which Consolidated Analysis compares its limit prices with
 * and View Metrics its DCF values: Yahoo's latest, or one typed in instead.
 *
 * The box belongs to this component, and sits OUTSIDE what each result
 * replaces, so a recompute never re-renders the box being typed in. Each
 * result reports Yahoo's latest price back with the `latest-price` event
 * (templates/partials/price_basis.html). The box starts empty and is filled
 * with it when the first one arrives - unless the box has the focus: an empty
 * box being typed in is someone about to enter a price of their own.
 *
 * A typed price stands until "use it" puts Yahoo's back, or the box is
 * emptied - which compares with Yahoo's again and, once the box is left,
 * shows it there. Either way it is the box's own change event that asks for
 * the recompute: the form's hx-trigger is what listens for it.
 *
 * TWO CURRENCIES, where the stock trades in one and reports in another: the
 * one it trades in, and the one its statements - and so the values beside the
 * box, Consolidated Analysis' limit prices or View Metrics' DCF values - are
 * in. Lever Style trades in HKD and reports in USD, so its USD values sit
 * better beside a USD price. The box starts in the statements' and
 * can switch; switching carries a typed price across at today's rate rather
 * than losing it, rounded as prices are shown - and switching back restores
 * what was typed, rather than a figure converted there and back. Whichever it
 * shows, the form sends it as `price_currency`, and a typed price is taken to
 * be in it. Without a rate between the two - the results report none - the
 * box stays in the one the stock trades in.
 */

function latestPrice(quoted, statements = null) {
  const switchable = Boolean(statements) && statements !== quoted;
  return {
    price: '',
    // The currency the stock trades in, and the one the values are in when it
    // differs - the box shows its price in one of them.
    quoted,
    statements: switchable ? statements : null,
    showing: switchable ? 'statements' : 'quoted',
    // Yahoo's latest, as the last result reported it - { price, currency, date,
    // statements, statements_price, rate } - or null when it has none.
    // `received` says whether any result has come yet.
    latest: null,
    received: false,
    // What one unit of the quoted currency is worth in the statements' today.
    rate: null,
    // The price as last typed, and in which currency the box was showing, so
    // switching back to that currency restores it exactly. The box's @input
    // keeps it (`typed`).
    typedAs: null,

    get currency() {
      return this.showing === 'statements' ? this.statements : this.quoted;
    },

    // Until a result says otherwise, the switch is offered on trust.
    get canSwitch() {
      return Boolean(this.statements) && (!this.received || this.rate !== null);
    },

    // Yahoo's latest in the currency the box shows.
    get latestShown() {
      if (!this.latest) return null;
      return this.showing === 'statements' ? this.latest.statements_price : this.latest.price;
    },

    report(detail) {
      this.received = true;
      this.latest = detail.price === null ? null : detail;
      if (detail.currency) this.quoted = detail.currency;
      this.rate = detail.rate ?? null;
      if (this.showing === 'statements' && !this.canSwitch) {
        // A price in the statements' currency means nothing in the other: the
        // box starts again from Yahoo's.
        this.showing = 'quoted';
        this.price = '';
      }
      if (this.latest && this.price === '' && document.activeElement !== this.$refs.input) {
        this.price = this.latestShown;
      }
    },

    get isLatest() {
      return this.latest !== null && this.price !== '' && Number(this.price) === Number(this.latestShown);
    },

    get status() {
      if (!this.received) return 'loading';
      if (this.price === '') return this.latest ? 'latest' : 'none';
      return this.isLatest ? 'latest' : 'typed';
    },

    typed() {
      this.typedAs = { showing: this.showing, price: this.price };
    },

    // Shows the price in the other currency: Yahoo's latest as it is, a typed
    // one as it was typed if it was typed in that currency, and otherwise
    // converted at today's rate.
    show(which) {
      if (which === this.showing || (which === 'statements' && !this.canSwitch)) return;
      const wasLatest = this.isLatest;
      const typed = this.price === '' ? null : Number(this.price);
      this.showing = which;
      if (wasLatest) {
        this.price = this.latestShown;
      } else if (this.typedAs && this.typedAs.showing === which && this.typedAs.price !== '') {
        this.price = this.typedAs.price;
      } else if (typed !== null && this.rate) {
        this.price = roundedPrice(which === 'statements' ? typed * this.rate : typed / this.rate);
      }
      this.changed();
    },

    useLatest() {
      this.price = this.latestShown;
      this.changed();
    },

    // Asks for the recompute the way typing does: the box's change event.
    changed() {
      this.$nextTick(() => this.$refs.input.dispatchEvent(new Event('change', { bubbles: true })));
    },
  };
}

// A converted price, rounded the way prices are shown: to the cent from 1 up,
// and to four significant figures under it - services/price_gap.py's
// `rounded_price`, which the server shows converted prices with.
function roundedPrice(value) {
  return String(Math.abs(value) >= 1 ? Number(value.toFixed(2)) : Number(value.toPrecision(4)));
}
