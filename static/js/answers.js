/*
 * The boxes that writing goes into on the Analyses pages - a question's answer
 * on a section page, and the reason or the theses on an analysis's verdict card -
 * which save themselves: a moment after typing stops, when the box is left, and when the
 * page is left with typing still unsaved - a link clicked mid-sentence - by a
 * request sent with `keepalive`, which outlives the page.
 *
 * A box sends its whole text, one request at a time: typing that lands while a
 * save is in flight is sent once it returns, so an older answer can never
 * arrive after, and overwrite, a newer one.
 *
 * One indicator for the whole page (the `answers` store, shown in the corner
 * by the page) rather than a status under every box: "Saving",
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
 *
 * A question's answer can fold (`collapsible` in templates/_macros.html): one
 * taller than a few lines starts folded down to its first lines, and a chevron
 * to its left, or a click on it, unfolds it. Each box remembers being unfolded
 * or folded again in this browser's localStorage, by its URL.
 *
 * Claude can fill a question's box too (static/js/claude.js). The server saves
 * what Claude writes, and the box is told by a `claude-answer` event and shows
 * it, as if it had been typed and saved here.
 */

// How long typing has to pause before it is saved.
const ANSWER_PAUSE_MS = 700;
// An answer taller than this, as drawn, is long enough to fold. A folded one
// shows about four lines (`.answer-collapsed`, static/css/input.css), so this
// leaves something worth unfolding.
const LONG_ANSWER_PX = 128;
// Where a box remembers being unfolded ('0') or folded again ('1'), by the URL
// its answer saves to - one per question.
const FOLDED_KEY = 'answer-folded:';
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

// Around the rendered text (x-ref="display", holding x-ref="content") and the
// <textarea> it is written in (x-ref="box"), prefilled with what is saved:
// x-data="answerBox({ url, field, value, collapsible, long })". `field` is the
// one field posted - an answer, or the reason, ELI5 thesis or thesis on an
// analysis's verdict card. A `collapsible` box folds a long answer down to its
// first lines; `long` is the server's guess at whether it is, until measured.
function answerBox({ url, field = 'answer', value, collapsible = false, long = false }) {
  return {
    // What is in the box, and what was last saved - which the rendered
    // answer is of.
    text: value,
    saved: value,
    editing: false,
    sending: false,
    again: false,
    pause: 0,
    long,
    // Long answers start folded, unless this box was last left unfolded.
    collapsed: readFolded(url) ?? true,

    get showing() {
      return !this.editing && this.text.trim() !== '' && this.text === this.saved;
    },

    get folded() {
      return collapsible && this.collapsed && this.long;
    },

    init() {
      window.addEventListener('pagehide', () => {
        if (this.text !== this.saved) sendAnswer(url, field, this.text, { keepalive: true });
      });
      if (collapsible) {
        this.$nextTick(() => this.measure());
        window.addEventListener('resize', () => this.measure());
      }
    },

    // Whether the answer as drawn is long enough to fold. Only while it is
    // shown: a hidden one has no height to go by, so it keeps what it had.
    measure(display = this.$refs.display, content = this.$refs.content) {
      if (!collapsible || display.hidden) return;
      this.long = content.scrollHeight > LONG_ANSWER_PX;
    },

    toggle() {
      this.collapsed = !this.folded;
      writeFolded(url, this.collapsed);
    },

    open(event) {
      if (event.target.closest('a') || !window.getSelection().isCollapsed) return;
      // A folded answer opens to be read first, then a click edits it.
      if (this.folded) {
        this.toggle();
        return;
      }
      this.edit();
    },

    // The answer just drawn - saved here, or by Claude - measured once it shows.
    drawn(html) {
      this.$refs.content.innerHTML = html;
      this.$nextTick(() => this.measure());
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

    // An answer Claude wrote and the server has saved (static/js/claude.js),
    // shown as if it had been typed here and saved: the box is out of the way
    // while Claude writes, so there is nothing of the box's own to keep.
    receive({ question, answer, html }, id) {
      if (question !== id) return;
      clearTimeout(this.pause);
      this.editing = false;
      this.text = answer;
      this.saved = answer;
      this.drawn(html);
      this.$root.toggleAttribute('data-answer-filled', Boolean(answer.trim()));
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
      const content = this.$refs.content;

      this.sending = true;
      const store = Alpine.store('answers');
      store.started();
      let html = null;
      try {
        const response = await sendAnswer(url, field, answer);
        if (response.ok) html = (await response.json()).html;
      } catch {
        // Unreachable server: reported as a failed save.
      }
      store.finished(html !== null);
      if (html !== null) {
        // The server's own rendering, which is all the display ever holds.
        content.innerHTML = html;
        this.saved = answer;
        // Stored trimmed, and nothing at all when that leaves it empty.
        // static/js/completion.js marks the question from this.
        root.toggleAttribute('data-answer-filled', Boolean(answer.trim()));
        this.$nextTick(() => this.measure(display, content));
      }
      this.sending = false;
      if (this.again) {
        this.again = false;
        this.save();
      }
    },
  };
}

// A box's remembered fold: true folded, false unfolded, null never touched.
// Storage can be unavailable - a private window, blocked site data - and then
// every box simply starts as long answers do.
function readFolded(url) {
  try {
    const stored = localStorage.getItem(FOLDED_KEY + url);
    return stored === null ? null : stored === '1';
  } catch {
    return null;
  }
}

function writeFolded(url, folded) {
  try {
    localStorage.setItem(FOLDED_KEY + url, folded ? '1' : '0');
  } catch {
    // Not remembered, which only means it starts folded next time.
  }
}

function sendAnswer(url, field, text, options = {}) {
  return fetch(url, { method: 'POST', body: new URLSearchParams({ [field]: text }), ...options });
}
