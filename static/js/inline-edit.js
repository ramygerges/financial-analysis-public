/*
 * Click-to-edit text that saves itself: a framework section's name and
 * description, a heading, a question. The markup is the `inline_edit` macro in
 * templates/_macros.html.
 *
 * Enter or clicking away saves; Escape puts the old text back. Saving posts the
 * one field to `url` and then shows the value the server says it stored -
 * trimmed, line breaks flattened - rather than what was typed, so the page
 * never shows text the database does not hold.
 *
 * A required field that is emptied and left is put back rather than saved: a
 * heading with no name is never what was meant. An optional one (a
 * description) saves empty.
 *
 * Sent with `keepalive`, so a save started by clicking away still lands when
 * the click was on a link and the page is already on its way out.
 *
 * Opening and closing the box dispatch `edit-start` and `edit-end`. A framework
 * tile listens for them, to stop opening its section while one of its texts is
 * being edited.
 *
 * With `swap`, a save answers with HTML rather than the stored value: the part
 * of the page the change redraws, which htmx swaps in for the element `swap`
 * names. My Portfolio's lot cells use it - a lot's date, size or price moves
 * its cost, gain, term and dividends and the totals above, which only the
 * server works out. The request carries HX-Request, which is what tells the
 * endpoint to answer that way. The text needs an id, which is how focus finds
 * its way back to it in the new HTML.
 */

function inlineEdit({ url, field, value, required = true, swap = null }) {
  return {
    value,
    draft: value,
    editing: false,
    saving: false,
    error: '',

    edit() {
      if (this.editing) return;
      this.draft = this.value;
      this.error = '';
      this.editing = true;
      this.$dispatch('edit-start');
      this.$nextTick(() => {
        const box = this.$refs.box;
        box.focus();
        // Number and date boxes have no text selection, and throw if asked to.
        if (box.type === 'text' || box.tagName === 'TEXTAREA') {
          box.setSelectionRange(box.value.length, box.value.length);
        }
        // Sizes a multi-line box to the text it opens with, in browsers that
        // need static/js/autogrow.js to do it.
        box.dispatchEvent(new Event('input', { bubbles: true }));
      });
    },

    keydown(event) {
      // Enter also confirms a character in an input method; that one is not a save.
      if (event.isComposing) return;
      if (event.key === 'Enter') {
        event.preventDefault();
        this.save(true);
      } else if (event.key === 'Escape') {
        event.preventDefault();
        this.close(true);
      }
    },

    // `refocus` puts focus back on the text after a save or cancel from the
    // keyboard. Not after a click away, which has put focus where it wanted.
    close(refocus) {
      if (!this.editing) return;
      this.editing = false;
      this.error = '';
      this.$dispatch('edit-end');
      if (refocus) this.$nextTick(() => this.$refs.display.focus());
    },

    async save(refocus = false) {
      if (!this.editing || this.saving) return;
      const draft = this.draft.trim();
      if (draft === this.value || (required && !draft)) {
        this.close(refocus);
        return;
      }

      this.saving = true;
      try {
        const response = await fetch(url, {
          method: 'POST',
          body: new URLSearchParams({ [field]: draft }),
          headers: swap ? { 'HX-Request': 'true' } : {},
          keepalive: true,
        });
        if (!response.ok) {
          const body = await response.json().catch(() => ({}));
          // The box stays open with the text in it, so nothing typed is lost.
          this.error = typeof body.detail === 'string' ? body.detail : 'Could not save - try again.';
          return;
        }
        if (swap) {
          this.redraw(await response.text(), refocus);
          return;
        }
        const body = await response.json().catch(() => ({}));
        this.value = body[field] ?? draft;
        this.close(refocus);
      } catch {
        this.error = 'Could not reach the server - try again.';
      } finally {
        this.saving = false;
      }
    },

    // Replaces this text, and whatever else the save changed, with the HTML
    // the server answered. Focus goes with the elements replaced, so it is put
    // back by id - on this text after Enter, or wherever a Tab took it in the
    // meantime - but not until Alpine has started on the new HTML: until then
    // x-cloak can still be hiding it, and a hidden element takes no focus.
    redraw(html, refocus) {
      const focus = refocus ? this.$refs.display.id : document.activeElement?.id;
      this.close(false);
      htmx.swap(swap, html, { swapStyle: 'outerHTML' });
      if (focus) setTimeout(() => document.getElementById(focus)?.focus());
    },
  };
}
