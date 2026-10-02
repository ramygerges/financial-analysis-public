/*
 * The answer boxes on a business analysis's section pages, which save
 * themselves: a moment after typing stops, when the box is left, and when the
 * page is left with typing still unsaved - a link clicked mid-sentence - by a
 * request sent with `keepalive`, which outlives the page.
 *
 * A box sends its whole text, one request at a time: typing that lands while a
 * save is in flight is sent once it returns, so an older answer can never
 * arrive after, and overwrite, a newer one.
 *
 * One indicator for the whole page (the `answers` store, shown in the corner
 * by analysis_section.html) rather than a status under every box: "Saving",
 * then "Saved" for a moment - or, until a later save gets through, that
 * something has not been saved.
 *
 * A save is answered with the answer rendered from Markdown, and once the box
 * is left that is shown in its place - a table pasted from an AI model reads
 * as a table. Only once what is in the box has been saved, though: until then
 * - a save still on its way, or one that failed - the box stays, so the page
 * never shows an answer other than the one being written. Clicking the
 * rendered answer opens the box again, as does reaching it with Tab - which
 * is how the box was reached when it was always there. A click on a link in
 * it opens the link instead, and a drag that selects some of it, to copy,
 * leaves it be.
 */

// How long typing has to pause before it is saved.
const ANSWER_PAUSE_MS = 700;
// How long "Saved" stays up.
const SAVED_SHOWN_MS = 1500;

document.addEventListener('alpine:init', () => {
  Alpine.store('answers', {
    pending: 0,
    failed: false,
    saved: false,
    hideSaved: 0,

    started() {
      this.pending += 1;
      this.saved = false;
    },

    finished(ok) {
      this.pending -= 1;
      this.failed = !ok;
      if (ok && !this.pending) {
        this.saved = true;
        clearTimeout(this.hideSaved);
        this.hideSaved = setTimeout(() => {
          this.saved = false;
        }, SAVED_SHOWN_MS);
      }
    },
  });
});

// Around the rendered answer (x-ref="display") and the <textarea> it is
// written in (x-ref="box"), prefilled with the saved answer:
// x-data="answerBox({ url, value })".
function answerBox({ url, value }) {
  return {
    // What is in the box, and what was last saved - which the rendered
    // answer is of.
    text: value,
    saved: value,
    editing: false,
    sending: false,
    again: false,
    pause: 0,

    get showing() {
      return !this.editing && this.text.trim() !== '' && this.text === this.saved;
    },

    init() {
      window.addEventListener('pagehide', () => {
        if (this.text !== this.saved) sendAnswer(url, this.text, { keepalive: true });
      });
    },

    open(event) {
      if (event.target.closest('a') || !window.getSelection().isCollapsed) return;
      this.edit();
    },

    edit() {
      this.editing = true;
      this.$nextTick(() => {
        const box = this.$refs.box;
        box.focus();
        box.setSelectionRange(box.value.length, box.value.length);
        // Sizes the box to the answer it opens with, in browsers that need
        // static/js/autogrow.js to do it.
        box.dispatchEvent(new Event('input', { bubbles: true }));
      });
    },

    leave() {
      this.editing = false;
      this.save();
    },

    typed() {
      clearTimeout(this.pause);
      this.pause = setTimeout(() => this.save(), ANSWER_PAUSE_MS);
    },

    async save() {
      clearTimeout(this.pause);
      if (this.sending) {
        this.again = true;
        return;
      }
      const answer = this.text;
      if (answer === this.saved) return;
      // Found now, not after the wait: Alpine resolves $root and $refs from
      // the element whose event led here - the box, whose own $el is not the
      // one marked `data-answer`.
      const root = this.$root;
      const display = this.$refs.display;

      this.sending = true;
      const store = Alpine.store('answers');
      store.started();
      let html = null;
      try {
        const response = await sendAnswer(url, answer);
        if (response.ok) html = (await response.json()).html;
      } catch {
        // Unreachable server: reported as a failed save.
      }
      store.finished(html !== null);
      if (html !== null) {
        // The server's own rendering, which is all the display ever holds.
        display.innerHTML = html;
        this.saved = answer;
        // Stored trimmed, and nothing at all when that leaves it empty.
        // static/js/completion.js marks the question from this.
        root.toggleAttribute('data-answer-filled', Boolean(answer.trim()));
      }
      this.sending = false;
      if (this.again) {
        this.again = false;
        this.save();
      }
    },
  };
}

function sendAnswer(url, answer, options = {}) {
  return fetch(url, { method: 'POST', body: new URLSearchParams({ answer }), ...options });
}
