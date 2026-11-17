/*
 * How a limit price, and the percentage under it, were worked out - opened by
 * resting the pointer on one in Consolidated Analysis' Valuation table.
 *
 * Both halves are on the page already, as JSON: the limit price's steps on its
 * cell (`data-limit-workings`), rendered with the table, and the percentage's
 * on the percentage's own slot (`data-gap-workings`), which the price box's
 * fragment replaces with every new price. Nothing is fetched on hover, and a
 * price typed in while the workings are open changes them where they are.
 *
 * RESTING, NOT PASSING. The table is crossed all the time on the way to
 * somewhere else, so the workings wait for the pointer to stay on one cell
 * for REST_MS. Once they are open the next cell's open almost at once - along
 * a row, one year after another - until the pointer has been off the limit
 * prices for a moment.
 *
 * They go on a click (the cells compare, and the rows drag) or Escape, and
 * that cell's stay shut until the pointer leaves it. A scroll carries them
 * along with their cell. A finger has no resting pointer, so touches open
 * nothing.
 */

// How long the pointer rests on a limit price before its workings open.
const REST_MS = 1500;
// While open, or just closed, how long before the next cell's open instead.
const WARM_MS = 100;
const COOL_MS = 600;
// Leaving a cell, how long before the workings go - long enough to cross the
// border into the next one without them flickering.
const LEAVE_MS = 80;
// The gap between the cell and the workings, and between them and the window's edge.
const OFFSET = 8;
const MARGIN = 8;
// The point is a 12px square turned on its corner; it aims at the middle of
// the cell's figure, or for an N/A one this far in from the cell's right.
const POINT_HALF = 6;
const POINT_INSET = 30;

function limitWorkings() {
  let showTimer = null;
  let hideTimer = null;
  let closedAt = -Infinity;
  // The cell whose workings are waiting to open, and the one shut by a click
  // or a scroll, which stays shut until the pointer leaves it.
  let pending = null;
  let dismissed = null;
  let listeners = [];

  const parse = (json) => {
    try {
      return json ? JSON.parse(json) : null;
    } catch {
      return null;
    }
  };

  return {
    open: false,
    cell: null,
    limit: null,
    gap: null,
    top: 0,
    left: 0,
    // Which side of the cell the workings are on, and how far along that
    // edge their point is.
    side: 'below',
    arrow: 0,

    init() {
      listeners = [
        [document, 'pointerover', (event) => this.over(event)],
        [document, 'pointerout', (event) => this.out(event)],
        [document, 'pointerdown', () => this.dismiss()],
        [document, 'keydown', (event) => event.key === 'Escape' && this.dismiss()],
        // Capturing, for the table's own scroll box as well as the window's:
        // the workings stay with their cell, and go once it leaves the pointer.
        [window, 'scroll', () => this.open && this.place(), { capture: true, passive: true }],
        [window, 'resize', () => this.open && this.place()],
        // A new price has filled the percentages in.
        [document, 'htmx:afterSettle', () => this.refresh()],
      ];
      for (const [target, type, handler, options] of listeners) target.addEventListener(type, handler, options);
    },

    destroy() {
      for (const [target, type, handler, options] of listeners) target.removeEventListener(type, handler, options);
      clearTimeout(showTimer);
      clearTimeout(hideTimer);
    },

    over(event) {
      if (event.pointerType === 'touch' || 'dragging' in document.documentElement.dataset) return;
      const cell = event.target.closest?.('[data-limit-workings]');
      if (!cell || cell === dismissed) return;
      clearTimeout(hideTimer);
      if (cell === this.cell || cell === pending) return;
      clearTimeout(showTimer);
      pending = cell;
      const warm = this.open || performance.now() - closedAt < COOL_MS;
      showTimer = setTimeout(() => this.show(cell), warm ? WARM_MS : REST_MS);
    },

    out(event) {
      const cell = event.target.closest?.('[data-limit-workings]');
      // Moving within the cell - onto its percentage, say - is not leaving it.
      if (!cell || cell.contains(event.relatedTarget)) return;
      if (cell === dismissed) dismissed = null;
      if (cell === pending) {
        clearTimeout(showTimer);
        pending = null;
      }
      if (this.open) {
        clearTimeout(hideTimer);
        hideTimer = setTimeout(() => this.hide(), LEAVE_MS);
      }
    },

    show(cell) {
      pending = null;
      if (!cell.isConnected) return;
      this.cell = cell;
      this.read();
      this.open = true;
      this.$nextTick(() => this.place());
    },

    // The cell's workings as they now stand: the percentage's slot is
    // replaced whenever the price changes, so it is looked up afresh.
    read() {
      this.limit = parse(this.cell.dataset.limitWorkings);
      this.gap = parse(this.cell.querySelector('[data-gap-workings]')?.dataset.gapWorkings);
    },

    refresh() {
      if (!this.open) return;
      if (!this.cell.isConnected) return this.hide();
      this.read();
      this.$nextTick(() => this.place());
    },

    hide() {
      clearTimeout(hideTimer);
      this.open = false;
      this.cell = null;
      closedAt = performance.now();
    },

    // Shut by the hand rather than by leaving: the next cell waits its full rest.
    dismiss() {
      clearTimeout(showTimer);
      dismissed = this.cell || pending || dismissed;
      pending = null;
      if (this.open) this.hide();
      closedAt = -Infinity;
    },

    // Under the cell, its right edge to the cell's - the figure is
    // right-aligned - or over it when there is no room underneath. Taller
    // than the room either way - the enterprise value's workings, in a
    // short window - it goes beside the cell instead, level with it as far
    // as the window allows. Always inside the window, and always pointing
    // at the figure.
    place() {
      const popover = this.$refs.popover;
      if (!this.cell || !popover) return;
      const cell = this.cell.getBoundingClientRect();
      const { offsetWidth: width, offsetHeight: height } = popover;
      const viewWidth = document.documentElement.clientWidth;
      const viewHeight = window.innerHeight;
      const room = {
        below: viewHeight - MARGIN - (cell.bottom + OFFSET),
        above: cell.top - OFFSET - MARGIN,
        left: cell.left - OFFSET - MARGIN,
        right: viewWidth - MARGIN - (cell.right + OFFSET),
      };
      this.side =
        ['below', 'above', 'left', 'right'].find((side) => room[side] >= (side === 'left' || side === 'right' ? width : height)) ||
        (room.below >= room.above ? 'below' : 'above');

      const figure = this.cell.querySelector('[data-figure]')?.getBoundingClientRect();
      const clamp = (value, low, high) => Math.max(low, Math.min(value, high));
      if (this.side === 'below' || this.side === 'above') {
        const top = this.side === 'below' ? cell.bottom + OFFSET : cell.top - OFFSET - height;
        this.top = clamp(top, MARGIN, viewHeight - height - MARGIN);
        this.left = clamp(cell.right - width, MARGIN, viewWidth - width - MARGIN);
        const aim = figure ? (figure.left + figure.right) / 2 : cell.right - POINT_INSET;
        this.arrow = clamp(aim - POINT_HALF - this.left, 12, width - 24);
      } else {
        const aim = figure ? (figure.top + figure.bottom) / 2 : (cell.top + cell.bottom) / 2;
        this.left = this.side === 'left' ? cell.left - OFFSET - width : cell.right + OFFSET;
        this.top = clamp(aim - height / 2, MARGIN, viewHeight - height - MARGIN);
        this.arrow = clamp(aim - POINT_HALF - this.top, 12, height - 24);
      }
    },
  };
}
