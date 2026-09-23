/*
 * View state for the portfolio table: sort order, which currency each money
 * column is shown in, and which columns are shown at all.
 *
 * IT LIVES OUTSIDE THE SWAPPED FRAGMENT, and that is the whole reason it is a
 * component rather than inline attributes. Refreshing prices posts to
 * /portfolio/refresh and replaces `#portfolio-table` wholesale, which destroys
 * every bit of Alpine state inside it. Mounting this on a wrapper the swap does
 * not touch means a refresh cannot silently reset the columns you chose or the
 * order you sorted by.
 *
 * Only the SORT is done from JavaScript. Column visibility and the USD/local
 * choice are `x-show` bindings in the template reading this state directly, so
 * they re-bind themselves on the new DOM after a swap with no help from here.
 * Row order cannot work that way - a table row has no CSS ordering that does not
 * break table layout - so it is re-applied on `htmx:after-swap`.
 *
 * Every figure is rendered server-side, in both currencies, by Jinja. Nothing
 * here formats a number: `format_ratio` stays the single definition of how money
 * is displayed, and this file only decides what is visible and in what order.
 */

const PORTFOLIO_VIEW_STORAGE_KEY = 'portfolio-view';

/* Which `data-` attribute each sortable column reads, and how to compare it.
   ISO dates compare correctly as text, so only the money columns need numbers.

   The percentage column has TWO attributes, because it is two different
   numbers: the USD return includes the currency's move since purchase, the
   local one does not. Sorting has to rank whichever is on screen, or the order
   contradicts the column - so its attribute is chosen at sort time.

   The gain AMOUNT has no such choice. Amounts in different currencies are not
   comparable at all (a 313,800 yen gain against a 1,950 dollar one ranks on
   nothing), so that column always sorts by its USD value however it is shown.

   Term ranks by the percentage of the shares held that are long-term, not by
   its label: Short is 0 and Long 100, so every Partial Long falls between them,
   and a position that is mostly long-term above one that barely is. */
const PORTFOLIO_SORT_KEYS = {
  purchased: { attribute: 'purchased', numeric: false },
  term: { attribute: 'term', numeric: true },
  'gain-percent': { attribute: 'gainPercent', localAttribute: 'gainPercentLocal', numeric: true },
  'gain-usd': { attribute: 'gainUsd', numeric: true },
  weight: { attribute: 'weight', numeric: true },
  dividend: { attribute: 'dividend', numeric: false },
  'total-usd': { attribute: 'totalUsd', numeric: true },
  'total-percent': { attribute: 'totalPercent', numeric: true },
};

/* Things in a row that are content even where they are not text: the Lots
   button (which already toggles - the row toggling as well would undo it), and
   icons such as a failed quote's. */
const ROW_CONTENT_SELECTOR = 'a, button, input, select, textarea, svg';

/* Whether a pointer event on a position's row landed on its empty space rather
   than on something the row shows.

   Decided by where the text sits on screen, not by which element was hit,
   because the element cannot tell: Purchased, Shares and Avg price hold their
   text directly in the <td>, so a click on the date and a click in the padding
   beside it arrive as the same target. The box around every visible text run
   in the cell counts as text - including the gap between an amount and its
   currency code - and the currency that is not showing has no box, so it drops
   out on its own. */
function isOnRowBackground(event) {
  if (event.target.closest(ROW_CONTENT_SELECTOR)) return false;
  const cell = event.target.closest('td');
  if (!cell) return true;

  const range = document.createRange();
  const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
  let left = Infinity;
  let top = Infinity;
  let right = -Infinity;
  let bottom = -Infinity;
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (!node.data.trim()) continue;
    range.selectNodeContents(node);
    const rect = range.getBoundingClientRect();
    if (!rect.width || !rect.height) continue;
    left = Math.min(left, rect.left);
    top = Math.min(top, rect.top);
    right = Math.max(right, rect.right);
    bottom = Math.max(bottom, rect.bottom);
  }

  const { clientX: x, clientY: y } = event;
  return !(x >= left && x <= right && y >= top && y <= bottom);
}

function portfolioView(columnKeys, hiddenByDefault = []) {
  return {
    // null means "as the server ordered it": ticker, then purchase date.
    sort: { key: null, direction: 'desc' },

    // Money columns default to USD - it is the only currency the whole
    // portfolio can be read in at once. 'local' shows each row in the currency
    // its own security trades in, which is why the header says "Local" rather
    // than naming one.
    ccy: { cost: 'usd', value: 'usd', gain: 'usd' },

    cols: {},
    picker: false,

    // Which positions have their lots showing. Per-ticker rather than a single
    // "expanded" flag so two can be open at once, and deliberately NOT
    // persisted - which lots you were looking at is about this glance, not a
    // preference worth restoring a week later.
    openLots: [],

    init() {
      // Most columns start visible; `hiddenByDefault` is for the ones that are
      // useful to have but not to look at every time - the company name, which
      // the ticker's tooltip already carries.
      this.cols = Object.fromEntries(
        columnKeys.map((key) => [key, !hiddenByDefault.includes(key)])
      );
      this.restore();

      // Re-sort the rows htmx just swapped in. Nothing else needs this: the
      // x-show bindings in the new markup read this state on their own.
      this.$watch('sort', () => this.applySort());
      // Switching the Gain column's currency switches which percentage the
      // table shows, so a percentage sort has to be re-run against the other
      // number.
      this.$watch('ccy', () => this.applySort());
      window.addEventListener('htmx:after-swap', () => this.applySort());
      this.$nextTick(() => this.applySort());
    },

    // ------------------------------------------------------------ persistence

    /* Preferences are per-browser conveniences, not data - a failed read just
       means the defaults, and never an error the user has to care about. */
    restore() {
      let saved;
      try {
        saved = JSON.parse(localStorage.getItem(PORTFOLIO_VIEW_STORAGE_KEY) || '{}');
      } catch (error) {
        return;
      }
      if (saved.sort && (saved.sort.key === null || PORTFOLIO_SORT_KEYS[saved.sort.key])) {
        this.sort = saved.sort;
      }
      for (const column of Object.keys(this.ccy)) {
        if (saved.ccy && (saved.ccy[column] === 'usd' || saved.ccy[column] === 'local')) {
          this.ccy[column] = saved.ccy[column];
        }
      }
      // Only keys this build still has - a column removed from the template
      // must not come back from a stale saved preference.
      for (const column of Object.keys(this.cols)) {
        if (saved.cols && typeof saved.cols[column] === 'boolean') {
          this.cols[column] = saved.cols[column];
        }
      }
    },

    persist() {
      try {
        localStorage.setItem(
          PORTFOLIO_VIEW_STORAGE_KEY,
          JSON.stringify({ sort: this.sort, ccy: this.ccy, cols: this.cols })
        );
      } catch (error) {
        /* Private browsing, or storage disabled. The view still works. */
      }
    },

    // ----------------------------------------------------------------- columns

    toggleColumn(key) {
      this.cols[key] = !this.cols[key];
      this.persist();
    },

    showAllColumns() {
      for (const key of Object.keys(this.cols)) this.cols[key] = true;
      this.persist();
    },

    /* Only columns hidden BEYOND the defaults. A page nobody has touched should
       not announce "1 hidden" just because the company name starts off. */
    get hiddenCount() {
      return Object.entries(this.cols).filter(
        ([key, shown]) => !shown && !hiddenByDefault.includes(key)
      ).length;
    },

    get isDefaultLayout() {
      return Object.entries(this.cols).every(
        ([key, shown]) => shown === !hiddenByDefault.includes(key)
      );
    },

    resetColumns() {
      for (const key of Object.keys(this.cols)) this.cols[key] = !hiddenByDefault.includes(key);
      this.persist();
    },

    // -------------------------------------------------------------------- lots

    isOpen(ticker) {
      return this.openLots.includes(ticker);
    },

    toggleLots(ticker) {
      this.openLots = this.isOpen(ticker)
        ? this.openLots.filter((t) => t !== ticker)
        : [...this.openLots, ticker];
    },

    /* The row's empty space works as a much bigger Lots button. Its text does
       not, so a figure can still be selected and copied without the row
       opening under it. */
    toggleLotsFromRow(event, ticker) {
      // Dragging out a selection ends in a click as well, and that click was
      // for the selection.
      if (!window.getSelection().isCollapsed) return;
      if (isOnRowBackground(event)) this.toggleLots(ticker);
    },

    /* A pointer only where a click will toggle, so hovering shows which of the
       two you are over - the text keeps its usual cursor. Set per move rather
       than in CSS because the edge of the text is not the edge of an element. */
    pointAtRow(event) {
      event.currentTarget.style.cursor = isOnRowBackground(event) ? 'pointer' : '';
    },

    // ---------------------------------------------------------------- currency

    toggleCurrency(column) {
      this.ccy[column] = this.ccy[column] === 'usd' ? 'local' : 'usd';
      this.persist();
    },

    currencyLabel(column) {
      return this.ccy[column] === 'usd' ? 'USD' : 'Local';
    },

    // -------------------------------------------------------------------- sort

    /* First click on a column sorts descending - for a gain column that is
       "biggest first", which is what you actually want to see. Clicking the
       active column again flips it. */
    sortBy(key) {
      if (this.sort.key === key) {
        this.sort = { key, direction: this.sort.direction === 'desc' ? 'asc' : 'desc' };
      } else {
        this.sort = { key, direction: 'desc' };
      }
      this.persist();
    },

    clearSort() {
      this.sort = { key: null, direction: 'desc' };
      this.persist();
    },

    sortIcon(key) {
      if (this.sort.key !== key) return 'chevron-up-down';
      return this.sort.direction === 'asc' ? 'chevron-up' : 'chevron-down';
    },

    applySort() {
      const body = document.getElementById('portfolio-rows');
      if (!body) return;

      // Each position is TWO rows - the summary and its (hidden) lots - and
      // they have to move together, or sorting would leave a position's lots
      // attached to somebody else's row.
      const rows = Array.from(body.querySelectorAll('tr[data-holding]'));
      if (!rows.length) return;

      // No sort chosen: the server's own order (ticker, then purchase date) is
      // already in the DOM, and `data-order` preserves it so returning to
      // unsorted does not need a round trip.
      const spec = PORTFOLIO_SORT_KEYS[this.sort.key];
      const sign = this.sort.direction === 'asc' ? 1 : -1;
      const attribute =
        spec && spec.localAttribute && this.ccy.gain === 'local' ? spec.localAttribute : spec && spec.attribute;

      rows.sort((left, right) => {
        if (!spec) return Number(left.dataset.order) - Number(right.dataset.order);

        const a = left.dataset[attribute];
        const b = right.dataset[attribute];

        // A holding with no price, or one that has never paid a dividend, has
        // no value to rank. Those sort to the bottom in BOTH directions -
        // flipping the order should not promote the rows that know nothing.
        const aMissing = a === undefined || a === '';
        const bMissing = b === undefined || b === '';
        if (aMissing || bMissing) {
          if (aMissing && bMissing) return Number(left.dataset.order) - Number(right.dataset.order);
          return aMissing ? 1 : -1;
        }

        if (spec.numeric) return sign * (Number(a) - Number(b));
        return sign * a.localeCompare(b);
      });

      for (const row of rows) {
        const lots = row.nextElementSibling;
        body.appendChild(row);
        if (lots && !lots.hasAttribute('data-holding')) body.appendChild(lots);
      }
    },
  };
}
