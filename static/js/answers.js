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

// On the answer's <textarea>, prefilled with the saved answer:
// x-data="answerBox(url)" @input="typed()" @blur="save()".
function answerBox(url) {
  return {
    saved: '',
    sending: false,
    again: false,
    pause: 0,

    init() {
      this.saved = this.$el.value;
      window.addEventListener('pagehide', () => {
        if (this.$el.value !== this.saved) sendAnswer(url, this.$el.value, { keepalive: true });
      });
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
      const answer = this.$el.value;
      if (answer === this.saved) return;

      this.sending = true;
      const store = Alpine.store('answers');
      store.started();
      let ok = false;
      try {
        ok = (await sendAnswer(url, answer)).ok;
      } catch {
        // Unreachable server: reported as a failed save.
      }
      store.finished(ok);
      if (ok) {
        this.saved = answer;
        // Stored trimmed, and nothing at all when that leaves it empty.
        // static/js/completion.js marks the question from this.
        this.$el.toggleAttribute('data-answer-filled', Boolean(answer.trim()));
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
