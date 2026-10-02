/*
 * Lists whose order is saved: the heading cards on a framework section page,
 * the questions within each heading, and Consolidated Analysis' table rows.
 * The list element carries this component; each item carries `data-order-id`.
 *
 * Two ways to move an item:
 *
 * - ARROWS, `move($el, -1)` / `move($el, 1)` - the headings. The item swaps
 *   with its neighbour and the two are played TRADING PLACES (`tradePlaces`),
 *   slowly enough to watch which card moved and which it swapped with.
 * - DRAGGING, `grab($el, $event)` on the row - the questions, picked up by
 *   their grip or any part of the row that does nothing else when pressed.
 *   The item lifts and follows the pointer, the others step aside to show
 *   where it will land, and it settles there when let go. Escape puts it back.
 *   The grip also takes the up and down arrow keys, as `move`, which then looks
 *   like a small drag.
 *
 * Either way the order the page then shows is posted WHOLE - every id, top to
 * bottom - to `url`, as repeated `field` values. Not "this one moved up":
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
// brand-500 (the app's focus-ring blue) for what was moved, slate-400 for what
// it traded places with.
const MOVED_COLOUR = '59 130 246';
const DISPLACED_COLOUR = '148 163 184';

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

    move(button, step) {
      const item = button.closest('[data-order-id]');
      const neighbour = step < 0 ? item.previousElementSibling : item.nextElementSibling;
      if (!neighbour || !neighbour.hasAttribute('data-order-id')) return;

      // FLIP: note where both are on screen - part-way through an animation,
      // if the last move is still playing, which getBoundingClientRect
      // includes - then swap them in the page and play each from there to its
      // new place. Cancelling first means the new place is measured without
      // the old animation's offset in it. Centres rather than tops, because a
      // lift scales the moved item about its centre.
      const pair = [item, neighbour];
      const before = pair.map(centre);
      pair.forEach(stopAnimating);
      if (step < 0) neighbour.before(item);
      else neighbour.after(item);

      // From a drag grip (the arrow keys), it looks like a small drag;
      // otherwise the two cards trade places.
      const fromGrip = button.hasAttribute('data-drag-handle');
      if (fromGrip) {
        stepAside(neighbour, before[1]);
        land(item, before[0] - centre(item), liftedLook(item));
      } else {
        tradePlaces(item, neighbour, before);
      }

      // Moving the item took focus off the control. Give it back - or to the
      // other arrow, when this one has just been hidden at the end of the list.
      const other = item.querySelector(`[data-move="${step < 0 ? 'down' : 'up'}"]`);
      const target = getComputedStyle(button).visibility === 'hidden' ? other : button;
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

    // Dragging a row: @pointerdown="grab($el, $event)" on the row itself.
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
        // selected to copy and which opens the box when clicked.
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
      // How far the others step to make room: the item's height, plus the gap
      // the list keeps between items.
      const gap = items[1].offsetTop - (items[0].offsetTop + items[0].offsetHeight);
      const room = item.offsetHeight + gap;
      const startY = event.clientY;
      // How far below the item's centre it was picked up, which it keeps.
      const grabbedAt = event.clientY - centre(item);
      let pointerY = event.clientY;
      let to = from;
      let dragging = false;
      let look = null;
      // Each other item's middle, from the top of the list: measured once, as
      // the drag starts, before anything steps aside.
      let middles = [];
      // The item's offset from its slot, which keeps it under the pointer.
      let dy = 0;
      let frame = 0;
      let finished = false;

      const follow = () => {
        const wanted = pointerY - grabbedAt;
        // Its new slot: after every other item whose middle it has passed.
        // The middles were measured before anything stepped aside, so the slot
        // cannot flicker while they move - and from the top of the list, whose
        // own place on screen moves only when it scrolls, in the window or in
        // a box of its own. (Not from offsetTop, which a positioned table row
        // measures from beyond any box it scrolls in.)
        const top = list.getBoundingClientRect().top;
        const slot = middles.filter((middle) => top + middle < wanted).length;
        if (slot !== to) {
          to = slot;
          others.forEach((other, index) => {
            const between = to > from ? index >= from && index < to : index >= to && index < from;
            other.style.transform = between ? `translateY(${to > from ? -room : room}px)` : '';
          });
        }
        dy = wanted - (centre(item) - dy);
        item.style.translate = `0 ${dy}px`;
      };

      // The box the list scrolls in, or the window.
      const scroller = scrollParent(list);
      const scrollNearEdges = () => {
        const box = scroller ? scroller.getBoundingClientRect() : { top: 0, bottom: window.innerHeight };
        const reach = Math.min(SCROLL_EDGE, (box.bottom - box.top) / 4);
        const top = box.top + reach;
        const bottom = box.bottom - reach;
        const speed = pointerY < top ? pointerY - top : pointerY > bottom ? pointerY - bottom : 0;
        if (speed) (scroller || window).scrollBy(0, speed / 4);
        frame = requestAnimationFrame(scrollNearEdges);
      };

      const onMove = (moved) => {
        if (moved.pointerId !== event.pointerId) return;
        pointerY = moved.clientY;
        if (!dragging) {
          if (Math.abs(pointerY - startY) < DRAG_THRESHOLD) return;
          dragging = true;
          row.setPointerCapture(event.pointerId);
          items.forEach(stopAnimating);
          const listTop = list.getBoundingClientRect().top;
          middles = others.map((other) => {
            const box = other.getBoundingClientRect();
            return box.top - listTop + box.height / 2;
          });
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
        const before = items.map(centre);
        others.forEach((other) => {
          other.style.transition = '';
          other.style.transform = '';
        });
        for (const property of [...Object.keys(look.lifted), 'scale', 'translate']) item.style[property] = '';
        if (to !== from) {
          if (to < others.length) others[to].before(item);
          else others[others.length - 1].after(item);
        }
        others.forEach((other) => stepAside(other, before[items.indexOf(other)]));
        land(item, before[from] - centre(item), look);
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
        const order = itemsOf(list).map((element) => [field, element.dataset.orderId]);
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

// The nearest ancestor that scrolls vertically, or null for the window.
function scrollParent(element) {
  for (let node = element.parentElement; node && node !== document.body; node = node.parentElement) {
    const overflow = getComputedStyle(node).overflowY;
    if ((overflow === 'auto' || overflow === 'scroll') && node.scrollHeight > node.clientHeight) return node;
  }
  return null;
}

function itemsOf(list) {
  return [...list.children].filter((element) => element.hasAttribute('data-order-id'));
}

function orderOf(list) {
  return itemsOf(list).map((element) => element.dataset.orderId).join();
}

function centre(element) {
  const box = element.getBoundingClientRect();
  return box.top + box.height / 2;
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
  [moved, displaced].forEach((card, index) => {
    const isMoved = card === moved;
    const layer = isMoved ? 2 : 1;
    card.animate(
      [
        { transform: `translateY(${before[index] - centre(card)}px)`, zIndex: layer },
        { transform: 'translateY(0)', zIndex: layer },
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
  const shift = before - centre(element);
  if (!shift) return;
  element.animate([{ transform: `translateY(${shift}px)` }, { transform: 'translateY(0)' }], {
    duration: SHIFT_MS,
    easing: 'ease-out',
  });
}

/*
 * How a picked-up item looks: on top, and on a tile of its card's own colour -
 * its background plus a spread shadow of the same colour for a margin, since
 * the item has no box of its own and would otherwise show the rows beneath it
 * through its gaps - with a drop shadow and the blue outline. `settled` is the
 * same with every colour faded out, for it to be let go into.
 */
function liftedLook(item) {
  const tile = getComputedStyle(item.closest('.card') ?? document.body).backgroundColor;
  const shape = { zIndex: 10, borderRadius: '6px', outlineStyle: 'solid', outlineWidth: '2px', outlineOffset: '10px' };
  return {
    lifted: {
      ...shape,
      backgroundColor: tile,
      boxShadow: `0 0 0 10px ${tile}, 0 18px 36px -12px rgb(0 0 0 / 0.5)`,
      outlineColor: `rgb(${MOVED_COLOUR} / 0.8)`,
    },
    settled: {
      ...shape,
      backgroundColor: 'transparent',
      boxShadow: '0 0 0 10px transparent, 0 18px 36px -12px rgb(0 0 0 / 0)',
      outlineColor: `rgb(${MOVED_COLOUR} / 0)`,
    },
  };
}

// A lifted item dropping `dy` pixels into its slot, then its lift fading away.
function land(item, dy, look) {
  const duration = SETTLE_MS + FADE_MS;
  item.animate(
    [
      { ...look.lifted, translate: `0 ${dy}px`, scale: '1.02', offset: 0, easing: 'ease-out' },
      { ...look.lifted, translate: '0 0', scale: '1', offset: SETTLE_MS / duration, easing: 'ease-in' },
      { ...look.settled, translate: '0 0', scale: '1', offset: 1 },
    ],
    { duration },
  );
}
