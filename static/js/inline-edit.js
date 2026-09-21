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
 */

function inlineEdit({ url, field, value, required = true }) {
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
        box.setSelectionRange(box.value.length, box.value.length);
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
          keepalive: true,
        });
        const body = await response.json().catch(() => ({}));
        if (!response.ok) {
          // The box stays open with the text in it, so nothing typed is lost.
          this.error = typeof body.detail === 'string' ? body.detail : 'Could not save - try again.';
          return;
        }
        this.value = body[field] ?? draft;
        this.close(refocus);
      } catch {
        this.error = 'Could not reach the server - try again.';
      } finally {
        this.saving = false;
      }
    },
  };
}
