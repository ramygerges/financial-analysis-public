/*
 * Lists whose order is saved: a framework's section tiles, the heading cards
 * on a framework section page, the questions within each heading, and
 * Consolidated Analysis' table rows. The list element carries this component;
 * each item carries `data-order-id`.
 *
 * Two ways to move an item:
 *
 * - ARROWS, `move($el, -1)` / `move($el, 1)` - the headings. The item swaps
 *   with its neighbour and the two are played TRADING PLACES (`tradePlaces`),
 *   slowly enough to watch which card moved and which it swapped with.
 * - DRAGGING, `grab($el, $event)` on the item - the questions, the rows and the
 *   tiles, picked up by their grip or any part of them that does nothing else
 *   when pressed. The item lifts and follows the pointer, the others step aside
 *   to show where it will land, and it settles there when let go. Escape puts
 *   it back. The grip also takes the arrow keys, as `move` - and on tiles, up
 *   and down as `moveRow` - which then looks like a small drag.
 *
 * A list laid out as a GRID - the section tiles, three to a row on a wide
 * screen - is dragged across its rows as well as down them. The item goes to
 * the place nearest where it is held, and the others step along into the
 * places that leaves them, from the end of one row to the start of the next
 * if need be. Any other list is dragged up and down only.
 *
 * Either way the order the page then shows is posted WHOLE - every id, first
 * to last - to `url`, as repeated `field` values. Not "this one moved up":
 * saving the same order twice changes nothing, and the server can refuse (409)
 * a list that has fallen out of step, such as one missing an item added in
 * another tab.
 *
 * One save at a time. Moves made while a save is in flight are folded into the
 * next one, so requests cannot arrive out of order and the last order saved is
 * always the last order shown. If a save fails the page reloads, so it shows
 * the order that is really stored rather than one that only looks saved. A
 * save that lands says so with an `order-saved` event from the list.
 *
 * Dragging near the top or bottom scrolls whatever the list scrolls in: the
 * window, or a box of its own - the table's rows scroll inside theirs, under a
 * header that stays put, and scrolling the window there would move nothing.
 *
 * Animations play even where the system asks for reduced motion: here the
 * movement IS the information - which item went where - and fading the cards
 * in place, which the headings did at first, left it unclear they had swapped.
 */

// Slow enough to watch two cards trade places. Never waited on: a click
// during the slide carries on from wherever the cards have got to.
const SLIDE_MS = 900;
// Slow away, slow in - so the start of the move is easy to catch.
const SLIDE_EASING = 'cubic-bezier(0.65, 0, 0.35, 1)';
// How long the highlights take to fade once things have landed.
const FADE_MS = 900;
// brand-600 (the app's one blue) for what was moved, slate-400 for what it
// traded places with.
const MOVED_COLOUR = '0 100 210';
const DISPLACED_COLOUR = '131 139 148';

// Dragging follows the hand, so its animations are quick: the others stepping
// aside, and the dragged item settling into its slot when let go.
const SHIFT_MS = 200;
const SETTLE_MS = 250;
// A drag starts once the pointer has moved this far, so a click on the grip
// that wobbles a pixel is not one.
const DRAG_THRESHOLD = 4;
// Within this distance of the top or bottom of the window, dragging scrolls it.
const SCROLL_EDGE = 80;

function reorderable(url, field) {
  return {
    saving: false,
    unsaved: false,

    // `step` places later, or earlier when it is negative: one from the
    // arrows, and from a grip's arrow keys one or - `moveRow` - a grid's row.
    // Whatever the item passes moves one place back the other way.
    move(control, step) {
      const item = control.closest('[data-order-id]');
      const items = itemsOf(item.parentElement);
      const to = items.indexOf(item) + step;
      if (!step || to < 0 || to >= items.length) return;
      const neighbour = items[to];

      // FLIP: note where each is on screen - part-way through an animation, if
      // the last move is still playing, which getBoundingClientRect includes -
      // then move the item in the page and play each from there to its new
      // place. Cancelling first means the new place is measured without the
      // old animation's offset in it. Centres rather than corners, because a
      // lift scales the moved item about its centre.
      //
      // From a drag grip (its arrow keys) it looks like a small drag, and as
      // when one is dropped, every item is played from where it was: in a
      // grid, a tile that changes rows can make the rows after it taller or
      // shorter. From the arrows, the two cards trade places.
      const fromGrip = control.hasAttribute('data-drag-handle');
      const moving = fromGrip ? items : [item, neighbour];
      const before = new Map(moving.map((element) => [element, centre(element)]));
      moving.forEach(stopAnimating);
      if (step < 0) neighbour.before(item);
      else neighbour.after(item);

      if (fromGrip) {
        moving.forEach((element) => element !== item && stepAside(element, before.get(element)));
        land(item, difference(before.get(item), centre(item)), liftedLook(item));
      } else {
        tradePlaces(item, neighbour, before);
      }

      // Moving the item took focus off the control. Give it back - or to the
      // other arrow, when this one has just been hidden at the end of the list.
      const other = item.querySelector(`[data-move="${step < 0 ? 'down' : 'up'}"]`);
      const target = getComputedStyle(control).visibility === 'hidden' ? other : control;
      target?.focus({ preventScroll: true });
      // Once it has landed, bring the control back into view if the move
      // carried it off the screen, so the next press is where the eye already
      // is. Smoothly, whatever the motion setting: a jump would lose the item
      // the eye has just followed there.
      setTimeout(
        () => target?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }),
        fromGrip ? SETTLE_MS : SLIDE_MS,
      );

      this.save(item.parentElement);
    },

    // Up a row of a grid, or down one (`direction` -1 or 1): as many places as
    // there are items to a row, or one in a single column. Down into a last
    // row too short to have a place below, to the end of it.
    moveRow(control, direction) {
      const item = control.closest('[data-order-id]');
      const items = itemsOf(item.parentElement);
      const from = items.indexOf(item);
      const columns = columnsOf(items);
      const row = Math.floor(from / columns) + direction;
      if (row < 0 || row > Math.floor((items.length - 1) / columns)) return;
      this.move(control, Math.min(from + direction * columns, items.length - 1) - from);
    },

    // Dragging an item: @pointerdown="grab($el, $event)" on the item itself.
    // Everything the drag needs is kept in this closure rather than on the
    // component, whose data Alpine makes reactive - it would wrap the DOM nodes
    // in proxies.
    //
    // THE PAGE ORDER STAYS PUT UNTIL THE DROP. The others step aside by
    // transform, and the item is moved in the page once, when let go. Moving
    // it on every pass would detach the row, and a browser releases pointer
    // capture from a detached element - the drag would drop itself.
    grab(row, event) {
      if (event.button !== 0 || !event.isPrimary) return;
      const onGrip = Boolean(event.target.closest('[data-drag-handle]'));
      if (!onGrip) {
        // Whatever in the row already does something when pressed keeps
        // doing it: the text (click to edit), its remove button, the answer -
        // its box, or the answer rendered (`tabindex`), whose text can be
        // selected to copy and which opens the box when clicked - and on a
        // tile, the link that opens its section, which covers the rest of it.
        if (event.target.closest('button, textarea, input, select, a, [tabindex]')) return;
        // And off the grip, only a mouse drags. A finger or a pen on the rest
        // of the row is scrolling the page - which the grip's
        // `touch-action: none` alone opts out of.
        if (event.pointerType !== 'mouse') return;
      }
      const item = row.closest('[data-order-id]');
      const list = item.parentElement;
      const items = itemsOf(list);
      if (items.length < 2) return;
      // No text selection starting under the drag. From the grip, by
      // cancelling the press outright, which also keeps the focus ring off the
      // grip. From elsewhere, by cancelling only the selection: the press still
      // moves focus, so an open question editor closes and saves as usual.
      const noSelecting = (started) => started.preventDefault();
      if (onGrip) event.preventDefault();
      else document.addEventListener('selectstart', noSelecting);
      // The pointer is captured only once the press has become a drag. Held
      // from the start, it would send the click that ends a press that never
      // moved to the row instead of what was clicked - and a table's cells do
      // something when clicked. Until then the window listens, wherever the
      // pointer wanders; once captured, the moves come to the row and bubble on.

      const from = items.indexOf(item);
      const others = items.filter((element) => element !== item);
      // In a grid the item follows the pointer sideways as well, and moving
      // sideways is enough to start a drag. In a list, only up and down count:
      // a table's cells can be dragged across to select their text.
      const across = isGrid(list);
      const start = { x: event.clientX, y: event.clientY };
      // How far from the item's centre it was picked up, which it keeps.
      const grabbedAt = difference(start, centre(item));
      let pointer = start;
      let to = from;
      let dragging = false;
      let look = null;
      // Where the item can be let go: measured once, as the drag starts.
      let places = null;
      // The item's offset from its slot, which keeps it under the pointer.
      let offset = { x: 0, y: 0 };
      let frame = 0;
      let finished = false;

      const follow = () => {
        const wanted = difference(pointer, grabbedAt);
        const slot = places.slot(wanted);
        if (slot !== to) {
          to = slot;
          // Each of the others shown in the place it would have if the item
          // were let go here: its own, or the next one along either way.
          others.forEach((other, index) => {
            const shift = places.shift(index < from ? index : index + 1, index < to ? index : index + 1);
            other.style.transform = shift ? `translate(${shift.x}px, ${shift.y}px)` : '';
          });
        }
        const now = centre(item);
        offset = { x: across ? wanted.x - (now.x - offset.x) : 0, y: wanted.y - (now.y - offset.y) };
        item.style.translate = `${offset.x}px ${offset.y}px`;
      };

      // The box the list scrolls in, or the window.
      const scroller = scrollParent(list);
      const scrollNearEdges = () => {
        const box = scroller ? scroller.getBoundingClientRect() : { top: 0, bottom: window.innerHeight };
        const reach = Math.min(SCROLL_EDGE, (box.bottom - box.top) / 4);
        const top = box.top + reach;
        const bottom = box.bottom - reach;
        const speed = pointer.y < top ? pointer.y - top : pointer.y > bottom ? pointer.y - bottom : 0;
        if (speed) (scroller || window).scrollBy(0, speed / 4);
        frame = requestAnimationFrame(scrollNearEdges);
      };

      const onMove = (moved) => {
        if (moved.pointerId !== event.pointerId) return;
        pointer = { x: moved.clientX, y: moved.clientY };
        if (!dragging) {
          const distance = across
            ? Math.hypot(pointer.x - start.x, pointer.y - start.y)
            : Math.abs(pointer.y - start.y);
          if (distance < DRAG_THRESHOLD) return;
          dragging = true;
          row.setPointerCapture(event.pointerId);
          items.forEach(stopAnimating);
          places = across ? gridPlaces(list, items) : listPlaces(list, items, item);
          look = liftedLook(item);
          Object.assign(item.style, look.lifted, { scale: '1.02' });
          others.forEach((other) => { other.style.transition = `transform ${SHIFT_MS}ms ease-out`; });
          // The cursor, no text selection, and no "Drag to move" label
          // appearing over the thing being dragged.
          document.documentElement.style.cursor = 'grabbing';
          document.documentElement.style.userSelect = 'none';
          document.documentElement.dataset.dragging = '';
          (scroller || window).addEventListener('scroll', follow, { passive: true });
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
        row.removeEventListener('lostpointercapture', onDrop);
        window.removeEventListener('keydown', onKey, true);
        (scroller || window).removeEventListener('scroll', follow);
        document.removeEventListener('selectstart', noSelecting);
        if (row.hasPointerCapture(event.pointerId)) row.releasePointerCapture(event.pointerId);
        document.documentElement.style.cursor = '';
        document.documentElement.style.userSelect = '';
        delete document.documentElement.dataset.dragging;
        if (!dragging) return;

        // FLIP everything from where it is on screen into the order it now
        // has: the item into slot `to` - or back into `from`, on Escape - and
        // the others out of their stepped-aside transforms into real places.
        if (!keep) to = from;
        const before = new Map(items.map((element) => [element, centre(element)]));
        others.forEach((other) => {
          other.style.transition = '';
          other.style.transform = '';
        });
        for (const property of [...Object.keys(look.lifted), 'scale', 'translate']) item.style[property] = '';
        if (to !== from) {
          if (to < others.length) others[to].before(item);
          else others[others.length - 1].after(item);
        }
        others.forEach((other) => stepAside(other, before.get(other)));
        land(item, difference(before.get(item), centre(item)), look);
        if (to !== from) this.save(list);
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
      row.addEventListener('lostpointercapture', onDrop);
      // Capturing, so this Escape is not also taken by anything else on the page.
      window.addEventListener('keydown', onKey, true);
    },

    async save(list) {
      this.unsaved = true;
      if (this.saving) return;
      this.saving = true;
      while (this.unsaved) {
        this.unsaved = false;
        const order = allItemsOf(list).map((element) => [field, element.dataset.orderId]);
        let saved = false;
        try {
          saved = (await fetch(url, { method: 'POST', body: new URLSearchParams(order) })).ok;
        } catch {
          // Unreachable server: handled as a failed save, below.
        }
        if (!saved) {
          window.location.reload();
          return;
        }
      }
      this.saving = false;
      list.dispatchEvent(new CustomEvent('order-saved', { bubbles: true }));
    },
  };
}

/*
 * Where a dragged item can be let go, measured once as the drag starts -
 * before anything has stepped aside, so the slot cannot flicker while they
 * move - and from the list's own corner, whose place on screen moves only when
 * it scrolls, in the window or in a box of its own. (Not from offsetTop, which
 * a positioned table row measures from beyond any box it scrolls in.)
 *
 * `slot(wanted)` is the place the item would land in, held with its centre at
 * `wanted`. `shift(from, to)` is how far one of the others steps to show it
 * moving from place `from` to place `to`, or null when it stays put.
 */

// A list, top to bottom: the item goes after every other item whose middle it
// has passed, and those it passes step over by its height.
function listPlaces(list, items, item) {
  const others = items.filter((element) => element !== item);
  // How far the others step to make room: the item's height, plus the gap the
  // list keeps between items.
  const gap = items[1].offsetTop - (items[0].offsetTop + items[0].offsetHeight);
  const room = item.offsetHeight + gap;
  const listTop = list.getBoundingClientRect().top;
  const middles = others.map((other) => {
    const box = other.getBoundingClientRect();
    return box.top - listTop + box.height / 2;
  });
  return {
    slot(wanted) {
      const top = list.getBoundingClientRect().top;
      return middles.filter((middle) => top + middle < wanted.y).length;
    },
    shift: (from, to) => (from === to ? null : { x: 0, y: (to - from) * room }),
  };
}

// A grid, row by row: the item goes to the place nearest it, and those it
// passes step into the place next to their own - its corner, whatever row
// that is in.
function gridPlaces(list, items) {
  const corner = list.getBoundingClientRect();
  const places = items.map((element) => {
    const box = element.getBoundingClientRect();
    return { x: box.left - corner.left, y: box.top - corner.top, width: box.width, height: box.height };
  });
  return {
    slot(wanted) {
      const now = list.getBoundingClientRect();
      const distances = places.map((place) =>
        Math.hypot(
          now.left + place.x + place.width / 2 - wanted.x,
          now.top + place.y + place.height / 2 - wanted.y,
        ),
      );
      return distances.indexOf(Math.min(...distances));
    },
    shift: (from, to) =>
      from === to ? null : { x: places[to].x - places[from].x, y: places[to].y - places[from].y },
  };
}

function isGrid(list) {
  return getComputedStyle(list).display.endsWith('grid');
}

// How many items there are to a row: those level with the first.
function columnsOf(items) {
  return items.filter((element) => element.offsetTop === items[0].offsetTop).length;
}

// The nearest ancestor that scrolls vertically, or null for the window.
function scrollParent(element) {
  for (let node = element.parentElement; node && node !== document.body; node = node.parentElement) {
    const overflow = getComputedStyle(node).overflowY;
    if ((overflow === 'auto' || overflow === 'scroll') && node.scrollHeight > node.clientHeight) return node;
  }
  return null;
}

// The items on show, which are what moves: one hidden from view (Consolidated
// Analysis' hidden rows) keeps its place in the page but takes none on screen.
function itemsOf(list) {
  return allItemsOf(list).filter((element) => element.getClientRects().length > 0);
}

// Every item, hidden or not - what a save posts, so the order is always whole.
function allItemsOf(list) {
  return [...list.children].filter((element) => element.hasAttribute('data-order-id'));
}

function orderOf(list) {
  return allItemsOf(list).map((element) => element.dataset.orderId).join();
}

// Where an element's centre is on screen.
function centre(element) {
  const box = element.getBoundingClientRect();
  return { x: box.left + box.width / 2, y: box.top + box.height / 2 };
}

// How far `point` is from `origin`, across and down.
function difference(point, origin) {
  return { x: point.x - origin.x, y: point.y - origin.y };
}

function stopAnimating(element) {
  element.getAnimations().forEach((animation) => animation.cancel());
}

/*
 * Two cards trading places, each played from where it was (`before`, the
 * screen positions of their centres) to where the page now has it.
 *
 * The moved card lifts - scales up a touch - slides OVER its neighbour and
 * settles; the neighbour slides the other way beneath it, dimmed as it passes.
 * Both are outlined until a moment after they land: blue for the card that was
 * moved, grey for the one it traded places with.
 */
function tradePlaces(moved, displaced, before) {
  [moved, displaced].forEach((card) => {
    const isMoved = card === moved;
    const layer = isMoved ? 2 : 1;
    const from = difference(before.get(card), centre(card));
    card.animate(
      [
        { transform: `translate(${from.x}px, ${from.y}px)`, zIndex: layer },
        { transform: 'translate(0, 0)', zIndex: layer },
      ],
      { duration: SLIDE_MS, easing: SLIDE_EASING },
    );
    card.animate(
      isMoved
        ? [{ scale: 1 }, { scale: 1.02, offset: 0.5 }, { scale: 1 }]
        : [{ opacity: 1 }, { opacity: 0.55, offset: 0.5 }, { opacity: 1 }],
      { duration: SLIDE_MS, easing: 'ease-in-out' },
    );
    outline(card, isMoved ? MOVED_COLOUR : DISPLACED_COLOUR);
  });
}

function outline(card, colour) {
  // An outline rather than a shadow: the card's own border is a box-shadow
  // (Tailwind's ring), which animating box-shadow would wipe out.
  const ring = (alpha, offset) => ({
    offset,
    outlineStyle: 'solid',
    outlineWidth: '2px',
    outlineOffset: '3px',
    outlineColor: `rgb(${colour} / ${alpha})`,
  });
  // Held at full strength through the slide, then faded out.
  const duration = SLIDE_MS + FADE_MS;
  card.animate([ring(0.8, 0), ring(0.8, SLIDE_MS / duration), ring(0, 1)], { duration });
}

// One of the others, stepping from where it was (`before`, its centre on
// screen) to its new slot while something is dragged past it.
function stepAside(element, before) {
  const shift = difference(before, centre(element));
  if (!shift.x && !shift.y) return;
  element.animate(
    [{ transform: `translate(${shift.x}px, ${shift.y}px)` }, { transform: 'translate(0, 0)' }],
    { duration: SHIFT_MS, easing: 'ease-out' },
  );
}

/*
 * How a picked-up item looks: on top, with a drop shadow and the blue outline.
 * `settled` is the same with every colour faded out, for it to be let go into.
 *
 * A tile is a card in a frame of its own - the frame is what moves - so the
 * shadow and outline only follow the card's rounded corners. A row has no box
 * of its own and would show the rows beneath it through its gaps, so it is put
 * on a tile of its card's colour: its background plus a spread shadow of the
 * same colour for a margin.
 */
function liftedLook(item) {
  const drop = (alpha) => `0 18px 36px -12px rgb(0 0 0 / ${alpha})`;
  const ring = (alpha) => `rgb(${MOVED_COLOUR} / ${alpha})`;
  const card = item.querySelector(':scope > .card');
  if (card) {
    const shape = {
      zIndex: 10,
      borderRadius: getComputedStyle(card).borderRadius,
      outlineStyle: 'solid',
      outlineWidth: '2px',
      outlineOffset: '3px',
    };
    return {
      lifted: { ...shape, boxShadow: drop(0.5), outlineColor: ring(0.8) },
      settled: { ...shape, boxShadow: drop(0), outlineColor: ring(0) },
    };
  }
  const tile = getComputedStyle(item.closest('.card') ?? document.body).backgroundColor;
  const shape = { zIndex: 10, borderRadius: '6px', outlineStyle: 'solid', outlineWidth: '2px', outlineOffset: '10px' };
  return {
    lifted: {
      ...shape,
      backgroundColor: tile,
      boxShadow: `0 0 0 10px ${tile}, ${drop(0.5)}`,
      outlineColor: ring(0.8),
    },
    settled: {
      ...shape,
      backgroundColor: 'transparent',
      boxShadow: `0 0 0 10px transparent, ${drop(0)}`,
      outlineColor: ring(0),
    },
  };
}

// A lifted item, `apart` from its slot across and down, dropping into it, then
// its lift fading away.
function land(item, apart, look) {
  const duration = SETTLE_MS + FADE_MS;
  item.animate(
    [
      { ...look.lifted, translate: `${apart.x}px ${apart.y}px`, scale: '1.02', offset: 0, easing: 'ease-out' },
      { ...look.lifted, translate: '0 0', scale: '1', offset: SETTLE_MS / duration, easing: 'ease-in' },
      { ...look.settled, translate: '0 0', scale: '1', offset: 1 },
    ],
    { duration },
  );
}
