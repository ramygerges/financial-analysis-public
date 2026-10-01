/*
 * vs S&P 500: which positions are compared, from when, and the table they are
 * picked from.
 *
 * THE PICK IS CLIENT STATE, like Compare Stocks' tickers. The ticked positions
 * and the start date live in this component, every change resubmits the form,
 * and the form's hidden inputs carry them; htmx swaps the comparison in
 * underneath. The table sits outside what is swapped, so a box is never
 * replaced while it is being clicked, and each position's own figures reach
 * it in the `benchmark-drawn` event every result sends (routers/benchmark.py).
 *
 * ONLY is the quick way to a single position: it unticks all the others. A
 * tick adds a position to the ones compared as a single portfolio.
 *
 * SINCE INCEPTION FOLLOWS THE PICK. It is sent as a blank start, and the server
 * starts from the first purchase of whatever is ticked - so one position bought
 * last year opens on the day it was bought rather than being clamped to it
 * with a notice. The date field shows that day, worked out here from the rows.
 */
function benchmarkView(options) {
  const tickers = options.positions.map((position) => position.ticker);
  const firstBought = Object.fromEntries(
    options.positions.map((position) => [position.ticker, position.first_purchase]),
  );
  const longDay = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short', year: 'numeric' });

  function formatDay(iso) {
    const parsed = new Date(`${iso}T00:00:00`);
    return Number.isNaN(parsed.getTime()) ? iso : longDay.format(parsed);
  }

  function signed(value, suffix) {
    const sign = value > 0 ? '+' : '';
    return `${sign}${Number(value).toFixed(2)}${suffix}`;
  }

  return {
    selected: options.selected,
    // A date, or blank for since inception.
    start: options.start,
    // Each position's own comparison from the last result, by ticker. Null
    // until the first result arrives.
    figures: null,

    allSelected() {
      return this.selected.length === tickers.length;
    },

    someSelected() {
      return this.selected.length > 0 && !this.allSelected();
    },

    isSelected(ticker) {
      return this.selected.includes(ticker);
    },

    isOnly(ticker) {
      return this.selected.length === 1 && this.selected[0] === ticker;
    },

    /* Blank for the whole portfolio, so it stays the whole portfolio as
       positions are added. Otherwise in table order rather than click order,
       so one choice always makes the same address. */
    tickersParam() {
      return this.allSelected() ? '' : tickers.filter((ticker) => this.selected.includes(ticker)).join(',');
    },

    /* The first purchase of whatever is ticked. ISO dates compare as text. */
    inception() {
      const days = this.selected.map((ticker) => firstBought[ticker]).filter(Boolean);
      return days.length ? days.reduce((earliest, day) => (day < earliest ? day : earliest)) : options.inception;
    },

    shownStart() {
      return this.start || this.inception();
    },

    choose(start) {
      this.start = start;
      this.recompute();
    },

    only(ticker) {
      this.selected = [ticker];
      this.recompute();
    },

    selectAll() {
      this.selected = [...tickers];
      this.recompute();
    },

    /* The header box: everything, or - when everything already is - nothing. */
    toggleAll() {
      this.selected = this.allSelected() ? [] : [...tickers];
      this.recompute();
    },

    /* On the next tick, so htmx serialises the hidden inputs after Alpine has
       written the new state into them. requestSubmit rather than triggering
       htmx directly because it runs the browser's own validation: a date
       before the field's min gets a message, where htmx would drop the request
       silently. The form is found now, not in the callback, as in
       compare-stocks.js.

       Nothing ticked is nothing to compare, so nothing is asked for: the page
       says so in the result's place until a box is ticked again. */
    recompute() {
      const form = this.$refs.form;
      this.$nextTick(() => {
        if (this.selected.length) form.requestSubmit();
      });
    },

    // ------------------------------------------------------------- the table

    /* A row's figures: undefined before the first result, null when that
       result had none for it - Yahoo could not price it, or the index had no
       history to compare with. */
    figure(ticker) {
      if (!this.figures) return undefined;
      return this.figures[ticker] || null;
    },

    /* One of a row's three numbers. A position not held at any point in the
       window has a dash for all three, not just its own: the index's figure
       beside it would be measured over days it has none of. */
    cell(ticker, key, suffix = '%') {
      const row = this.figure(ticker);
      if (row === undefined) return '…';
      if (!row || row.percent === null || row[key] === null) return '—';
      return signed(row[key], suffix);
    },

    tone(ticker, key) {
      const row = this.figure(ticker);
      const value = row && row.percent !== null ? row[key] : null;
      if (!value) return '';
      return value > 0 ? 'text-emerald-600 dark:text-emerald-400' : 'text-rose-600 dark:text-rose-400';
    },

    /* The days a row's figures cover, for its tooltip. */
    span(ticker) {
      const row = this.figure(ticker);
      if (!row) return '';
      if (row.missing) return 'Yahoo served no usable price history for it over this window';
      if (row.percent === null) return 'Not held at any point in this window';
      const through = row.sold_out ? `${formatDay(row.end)}, when it was sold out` : formatDay(row.end);
      return `${formatDay(row.start)} – ${through}`;
    },
  };
}
