/*
 * The Company Screener's columns, arranged on the page and kept that way.
 *
 * MOVING. A column is dragged by its header - by its grip, or with a mouse by
 * any of it, the sort link included: pressed and let go, the link sorts as it
 * always has; moved first, it carries the column instead. The column lifts and
 * follows the pointer across, the others step aside to show where it will
 * land, and it settles there when let go. Escape puts it back. The grip also
 * takes the left and right arrow keys, a place at a time. Dragging near either
 * edge of the table scrolls it, for a table wider than the screen.
 *
 * Ticker stays first: it has no grip and is no column of these.
 *
 * HIDING. The eye under a header takes its column out of the results and lists
 * it under Hidden columns, below them - a table of its own, folded away until
 * opened, with the hidden columns' figures greyed beside each ticker and a box
 * on each to tick it back. A column ticked back stays listed - ticked - while
 * the list is open, so a tick by mistake is undone where it was made.
 *
 * Both tables carry every column from the start, so nothing is fetched to hide
 * or show one: a stylesheet the page writes keys each column's display to the
 * list of hidden ones on its table (`data-hide` on the results, `data-listed`
 * on Hidden columns), and those two attributes are all that changes.
 *
 * SAVING. The order is posted WHOLE - every column, left to right, hidden ones
 * where they sit - whenever it changes; a column hidden or shown is posted on
 * its own. One order save at a time, with moves made during one folded into
 * the next, so the last order saved is the last one shown. Any save that fails
 * reloads the page, which then shows what is really stored.
 */

// Quick, as dragging is: the others stepping aside, and the column settling
// into its place when let go, then its highlight fading.
const COLUMN_SHIFT_MS = 200;
const COLUMN_SETTLE_MS = 250;
const COLUMN_FADE_MS = 700;
// A drag starts once the pointer has moved this far across, so a click on the
// sort link that wobbles a pixel is still a click.
const COLUMN_DRAG_THRESHOLD = 4;
// Within this distance of the table's left or right edge, dragging scrolls it.
const COLUMN_SCROLL_EDGE = 60;
// brand-600, the app's one blue, for the column being moved.
const COLUMN_LIFT = '0 100 210';

function screenerColumns(hidden, customized, urls) {
  return {
    hidden,
    customized,
    saving: false,
    unsaved: false,

    isHidden(key) {
      return this.hidden.includes(key);
    },

    async setHidden(key, hide) {
      if (hide === this.isHidden(key)) return;
      this.hidden = hide ? [...this.hidden, key] : this.hidden.filter((name) => name !== key);
      this.customized = true;
      await postColumnChange(urls.visibility, { column: key, hidden: hide ? 'true' : 'false' });
    },

    async reset() {
      if (await postColumnChange(urls.reset, {})) window.location.reload();
    },

    // One place left or right (`step` -1 or 1) among the columns on show, from
    // a grip's arrow keys. A hidden column keeps its place in the order.
    move(control, step) {
      const header = control.closest('th[data-column]');
      const table = header.closest('table');
      const shown = shownColumnHeaders(table);
      const to = shown.indexOf(header) + step;
      if (to < 0 || to >= shown.length) return;
      const key = header.dataset.column;
      const neighbour = shown[to].dataset.column;
      const order = columnOrder(table).filter((name) => name !== key);
      order.splice(order.indexOf(neighbour) + (step > 0 ? 1 : 0), 0, key);

      const before = columnPositions(table);
      this.arrange(order);
      playColumnsFrom(table, before, key, null);
      control.focus({ preventScroll: true });
      setTimeout(() => control.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'smooth' }), COLUMN_SETTLE_MS);
      this.save(table);
    },

    // Every table of columns (the results, and Hidden columns) put in `order`.
    arrange(order) {
      this.$root.querySelectorAll('table[data-columns-table]').forEach((table) => {
        for (const row of table.rows) {
          const cells = new Map([...row.cells].filter((cell) => cell.dataset.column).map((cell) => [cell.dataset.column, cell]));
          order.forEach((key) => cells.has(key) && row.appendChild(cells.get(key)));
        }
      });
    },

    // Dragging a column: @pointerdown="grab($el, $event)" on its header. As in
    // reorder.js, the page order stays put until the drop - the columns move by
    // transform - and everything the drag needs lives in this closure rather
    // than on the component, whose data Alpine makes reactive.
    grab(header, event) {
      if (event.button !== 0 || !event.isPrimary) return;
      const onGrip = Boolean(event.target.closest('[data-drag-handle]'));
      if (!onGrip) {
        // The eye keeps hiding. The sort link is let through: it only sorts
        // when the press never became a drag.
        if (event.target.closest('button, input, select, textarea')) return;
        // Off the grip only a mouse drags; a finger there is scrolling.
        if (event.pointerType !== 'mouse') return;
      }
      const table = header.closest('table');
      const shown = shownColumnHeaders(table);
      if (shown.length < 2) return;
      const noSelecting = (started) => started.preventDefault();
      if (onGrip) event.preventDefault();
      else document.addEventListener('selectstart', noSelecting);

      const key = header.dataset.column;
      const from = shown.indexOf(header);
      const others = shown.filter((element) => element !== header);
      const scroller = table.closest('.overflow-x-auto');
      const start = { x: event.clientX, scroll: scroller ? scroller.scrollLeft : 0 };
      let pointerX = start.x;
      let to = from;
      let dragging = false;
      let finished = false;
      let frame = 0;
      // Measured once, as the drag starts: where each of the others' middles
      // is across the header row, and how wide the dragged column is.
      let middles = null;
      let width = 0;
      let grabbedFrom = 0;
      let draggedCells = [];
      let othersCells = [];
      let look = null;

      const follow = () => {
        const scrolled = (scroller ? scroller.scrollLeft : 0) - start.scroll;
        const offset = pointerX - start.x + scrolled;
        draggedCells.forEach((cell) => { cell.style.translate = `${offset}px 0`; });
        // The column's middle on screen now, against the others' as they were.
        const rowLeft = header.parentElement.getBoundingClientRect().left;
        const centre = pointerX - grabbedFrom;
        const slot = middles.filter((middle) => rowLeft + middle < centre).length;
        if (slot === to) return;
        to = slot;
        // Each of the others in the place it would have if let go here: its
        // own, or one along - by the dragged column's width - either way.
        others.forEach((other, index) => {
          const was = index < from ? index : index + 1;
          const would = index < to ? index : index + 1;
          const shift = (would - was) * width;
          othersCells[index].forEach((cell) => { cell.style.transform = shift ? `translateX(${shift}px)` : ''; });
        });
      };

      const scrollNearEdges = () => {
        if (scroller) {
          const box = scroller.getBoundingClientRect();
          const reach = Math.min(COLUMN_SCROLL_EDGE, box.width / 4);
          const speed = pointerX < box.left + reach ? pointerX - (box.left + reach)
            : pointerX > box.right - reach ? pointerX - (box.right - reach) : 0;
          if (speed) scroller.scrollBy(speed / 4, 0);
        }
        frame = requestAnimationFrame(scrollNearEdges);
      };

      const onMove = (moved) => {
        if (moved.pointerId !== event.pointerId) return;
        pointerX = moved.clientX;
        if (!dragging) {
          if (Math.abs(pointerX - start.x) < COLUMN_DRAG_THRESHOLD) return;
          dragging = true;
          header.setPointerCapture(event.pointerId);
          table.querySelectorAll('[data-column]').forEach(stopColumnAnimating);
          const rowLeft = header.parentElement.getBoundingClientRect().left;
          middles = others.map((other) => {
            const box = other.getBoundingClientRect();
            return box.left - rowLeft + box.width / 2;
          });
          const box = header.getBoundingClientRect();
          width = box.width;
          grabbedFrom = start.x - (box.left + box.width / 2);
          draggedCells = columnCells(table, key);
          othersCells = others.map((other) => columnCells(table, other.dataset.column));
          look = liftedColumnLook(table);
          draggedCells.forEach((cell) => Object.assign(cell.style, look.lifted));
          othersCells.flat().forEach((cell) => { cell.style.transition = `transform ${COLUMN_SHIFT_MS}ms ease-out`; });
          document.documentElement.style.cursor = 'grabbing';
          document.documentElement.style.userSelect = 'none';
          document.documentElement.dataset.dragging = '';
          scroller?.addEventListener('scroll', follow, { passive: true });
          frame = requestAnimationFrame(scrollNearEdges);
        }
        follow();
      };

      const finish = (keep) => {
        if (finished) return;
        finished = true;
        cancelAnimationFrame(frame);
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onDrop);
        window.removeEventListener('pointercancel', onDrop);
        header.removeEventListener('lostpointercapture', onDrop);
        window.removeEventListener('keydown', onKey, true);
        scroller?.removeEventListener('scroll', follow);
        document.removeEventListener('selectstart', noSelecting);
        if (header.hasPointerCapture(event.pointerId)) header.releasePointerCapture(event.pointerId);
        document.documentElement.style.cursor = '';
        document.documentElement.style.userSelect = '';
        delete document.documentElement.dataset.dragging;
        if (!dragging) return;

        // The press became a drag, so the click that ends it is not a sort.
        const swallow = (click) => {
          click.preventDefault();
          click.stopPropagation();
        };
        window.addEventListener('click', swallow, { capture: true, once: true });
        setTimeout(() => window.removeEventListener('click', swallow, { capture: true }), 0);

        // Everything played from where it is on screen into the order it now
        // has: the column into place `to` - or back to `from`, on Escape - and
        // the others out of their stepped-aside transforms.
        if (!keep) to = from;
        const before = columnPositions(table);
        othersCells.flat().forEach((cell) => {
          cell.style.transition = '';
          cell.style.transform = '';
        });
        draggedCells.forEach((cell) => {
          for (const property of [...Object.keys(look.lifted), 'translate']) cell.style[property] = '';
        });
        if (to !== from) {
          const order = columnOrder(table).filter((name) => name !== key);
          const target = others[Math.min(to, others.length - 1)].dataset.column;
          order.splice(order.indexOf(target) + (to >= others.length ? 1 : 0), 0, key);
          this.arrange(order);
        }
        playColumnsFrom(table, before, key, look);
        if (to !== from) this.save(table);
      };

      const onDrop = (ended) => {
        if (ended.pointerId === event.pointerId) finish(true);
      };
      const onKey = (pressed) => {
        if (pressed.key !== 'Escape') return;
        pressed.preventDefault();
        pressed.stopPropagation();
        finish(false);
      };

      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onDrop);
      window.addEventListener('pointercancel', onDrop);
      header.addEventListener('lostpointercapture', onDrop);
      // Capturing, so this Escape is not also taken by anything else on the page.
      window.addEventListener('keydown', onKey, true);
    },

    async save(table) {
      this.unsaved = true;
      this.customized = true;
      if (this.saving) return;
      this.saving = true;
      while (this.unsaved) {
        this.unsaved = false;
        const order = columnOrder(table).map((key) => ['column', key]);
        let saved = false;
        try {
          saved = (await fetch(urls.order, { method: 'POST', body: new URLSearchParams(order) })).ok;
        } catch {
          // Unreachable server: handled as a failed save, below.
        }
        if (!saved) {
          window.location.reload();
          return;
        }
      }
      this.saving = false;
    },
  };
}

// A POST of `fields`, reloading the page if it does not land. Whether it did.
async function postColumnChange(url, fields) {
  let saved = false;
  try {
    saved = (await fetch(url, { method: 'POST', body: new URLSearchParams(fields) })).ok;
  } catch {
    // Unreachable server: handled as a failed save, below.
  }
  if (!saved) window.location.reload();
  return saved;
}

// The movable columns' headers, left to right - every one, or those on show.
function columnHeaders(table) {
  return [...table.tHead.rows[0].cells].filter((cell) => cell.dataset.column);
}

function shownColumnHeaders(table) {
  return columnHeaders(table).filter((cell) => cell.getClientRects().length > 0);
}

function columnOrder(table) {
  return columnHeaders(table).map((cell) => cell.dataset.column);
}

// A column's cells, header and figures, top to bottom.
function columnCells(table, key) {
  return [...table.querySelectorAll(`[data-column="${CSS.escape(key)}"]`)];
}

// Where each column on show is across the screen: its header's middle,
// part-way through any move still playing.
function columnPositions(table) {
  return new Map(shownColumnHeaders(table).map((cell) => {
    const box = cell.getBoundingClientRect();
    return [cell.dataset.column, box.left + box.width / 2];
  }));
}

function stopColumnAnimating(element) {
  element.getAnimations().forEach((animation) => animation.cancel());
}

// Each column on show played from where it was (`before`) to where it is now.
// The moved one (`moved`) settles with its lift fading, when it was lifted
// (`look`); the rest slide.
function playColumnsFrom(table, before, moved, look) {
  for (const header of shownColumnHeaders(table)) {
    const key = header.dataset.column;
    const box = header.getBoundingClientRect();
    const apart = (before.get(key) ?? box.left + box.width / 2) - (box.left + box.width / 2);
    const cells = columnCells(table, key);
    if (key === moved && look) {
      const duration = COLUMN_SETTLE_MS + COLUMN_FADE_MS;
      cells.forEach((cell) => cell.animate(
        [
          { ...look.lifted, translate: `${apart}px 0`, offset: 0, easing: 'ease-out' },
          { ...look.lifted, translate: '0 0', offset: COLUMN_SETTLE_MS / duration, easing: 'ease-in' },
          { ...look.settled, translate: '0 0', offset: 1 },
        ],
        { duration },
      ));
    } else if (apart) {
      cells.forEach((cell) => cell.animate(
        [{ transform: `translateX(${apart}px)` }, { transform: 'translateX(0)' }],
        { duration: key === moved ? COLUMN_SETTLE_MS : COLUMN_SHIFT_MS, easing: 'ease-out' },
      ));
    }
  }
}

// How a picked-up column looks: over the others, on a blue-tinted tile of its
// card's colour - opaque, so the columns it passes do not show through - with
// a blue rule down each side. `settled` is the same with the colour faded out.
function liftedColumnLook(table) {
  const card = getComputedStyle(table.closest('.card') ?? document.body).backgroundColor;
  const shape = { position: 'relative', zIndex: 10 };
  return {
    lifted: {
      ...shape,
      backgroundColor: `color-mix(in srgb, rgb(${COLUMN_LIFT}) 9%, ${card})`,
      boxShadow: `inset 2px 0 0 rgb(${COLUMN_LIFT} / 0.7), inset -2px 0 0 rgb(${COLUMN_LIFT} / 0.7)`,
    },
    settled: {
      ...shape,
      backgroundColor: `rgb(${COLUMN_LIFT} / 0)`,
      boxShadow: `inset 2px 0 0 rgb(${COLUMN_LIFT} / 0), inset -2px 0 0 rgb(${COLUMN_LIFT} / 0)`,
    },
  };
}
