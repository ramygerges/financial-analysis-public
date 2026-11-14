/*
 * The Company Screener's Industry filter: a box that finds an industry from
 * whatever letters are typed, rather than a dropdown of two hundred to scroll.
 *
 * Every industry is on the page from the start, with how many companies are
 * filed under it - there are few enough that matching here, on each keystroke,
 * beats a request per keystroke. What the form sends is a hidden field holding
 * the industry picked, exactly as stored; the box is only for finding it. So a
 * half-typed word never filters anything: leaving the box puts back the
 * industry that was picked, or Any if the box was emptied.
 *
 * MATCHING, best first - and within each, the tighter match first, then by name:
 *
 *   1. the name starts with what is typed       "soft"     Software - Application
 *   2. each word typed starts a word of it      "agri inp" Agricultural Inputs
 *   3. what is typed appears in it              "ware"     Software - Infrastructure
 *   4. its letters appear in it, in order       "sw app"   SoftWare - APPlication
 *
 * Case and punctuation aside. The fourth is loose - "semi" would find Shell
 * Companies - so it is only offered when nothing matches better: it is for
 * abbreviations and slips ("sofware"), not for padding out a good list. The
 * letters that matched are shown bold.
 *
 * The keys are a combobox's: the arrows move through the matches, Enter takes
 * the one highlighted - the best, as soon as anything is typed - and Escape
 * puts the box back as it was. With the list closed, Enter submits the search.
 */

function industrySearch(industries, initial) {
  const options = industries.map(([name, count]) => ({ name, count }));
  return {
    query: initial,
    selected: initial,
    open: false,
    highlighted: -1,
    matches: [],
    // Set while a press is focusing the box, so letting go does not undo the
    // select-all `show` just did - which Safari, for one, would.
    pressing: false,

    // Opening shows every industry, the one picked highlighted, to browse as a
    // dropdown would; the text is selected so typing starts afresh.
    show() {
      this.$refs.box.select();
      this.matches = options.map((option) => ({ ...option, parts: [{ text: option.name, hit: false }] }));
      this.highlighted = options.findIndex((option) => option.name === this.selected);
      this.open = true;
      this.$nextTick(() => this.reveal());
    },

    filter() {
      const query = this.query.trim();
      if (!query) {
        this.matches = options.map((option) => ({ ...option, parts: [{ text: option.name, hit: false }] }));
        this.highlighted = -1;
      } else {
        this.matches = rankIndustries(options, query);
        this.highlighted = this.matches.length ? 0 : -1;
      }
      this.open = true;
      this.$nextTick(() => this.reveal());
    },

    move(step) {
      if (!this.open) return this.show();
      if (!this.matches.length) return;
      const count = this.matches.length;
      this.highlighted = this.highlighted < 0 ? (step > 0 ? 0 : count - 1) : (this.highlighted + step + count) % count;
      this.$nextTick(() => this.reveal());
    },

    // Enter: the highlighted industry, if the list is open on one. Otherwise
    // the form submits as usual - with what was picked, never the half-typed.
    choose(event) {
      if (!this.open) {
        this.settle();
        return;
      }
      event.preventDefault();
      if (this.highlighted >= 0) this.pick(this.matches[this.highlighted].name);
      else if (!this.query.trim()) this.pick('');
    },

    pick(name) {
      this.selected = name;
      this.query = name;
      this.$refs.value.value = name;
      this.close();
    },

    clear() {
      this.pick('');
      this.$refs.box.focus();
    },

    // Escape: the box back to what was picked, and the list away.
    cancel() {
      this.query = this.selected;
      this.close();
    },

    // Leaving the box - a click elsewhere, or Tab. An industry typed out in
    // full counts as picked; an emptied box is Any; anything else goes back.
    settle() {
      const typed = this.query.trim().toLowerCase();
      if (!typed) this.selected = '';
      else {
        const exact = options.find((option) => option.name.toLowerCase() === typed);
        if (exact) this.selected = exact.name;
      }
      this.query = this.selected;
      this.$refs.value.value = this.selected;
      this.close();
    },

    close() {
      this.open = false;
      this.highlighted = -1;
    },

    // The highlighted row scrolled into the list's view.
    reveal() {
      this.$refs.list?.querySelector(`[data-index="${this.highlighted}"]`)?.scrollIntoView({ block: 'nearest' });
    },
  };
}

/*
 * The industries that match `query`, best first, each with its name cut into
 * parts - `{ text, hit }` - so the letters that matched can be shown bold.
 */
function rankIndustries(options, query) {
  const ranked = [];
  for (const option of options) {
    const found = matchIndustry(option.name, query);
    if (found) ranked.push({ ...option, ...found, parts: industryParts(option.name, found.hits) });
  }
  const best = ranked.some((match) => match.tier < 4) ? ranked.filter((match) => match.tier < 4) : ranked;
  return best.sort((a, b) => a.tier - b.tier || a.spread - b.spread || a.name.localeCompare(b.name));
}

// How `name` matches `query`, or null: its tier (1 to 4, as listed at the top
// of this file), how spread out the match is, and which letters of the name it
// used.
function matchIndustry(name, query) {
  const lower = name.toLowerCase();
  const typed = query.trim().toLowerCase().replace(/\s+/g, ' ');
  const range = (start, length) => Array.from({ length }, (_, i) => start + i);

  // 1. The name starts with it.
  if (lower.startsWith(typed)) return { tier: 1, spread: 0, hits: range(0, typed.length) };

  // 2. Each word typed starts a word of the name, each a different one.
  const typedWords = typed.split(/[^a-z0-9]+/).filter(Boolean);
  const nameWords = [...lower.matchAll(/[a-z0-9]+/g)].map((word) => ({ text: word[0], at: word.index }));
  if (typedWords.length) {
    const used = new Set();
    const hits = [];
    let spread = 0;
    const all = typedWords.every((word) => {
      const index = nameWords.findIndex((candidate, i) => !used.has(i) && candidate.text.startsWith(word));
      if (index < 0) return false;
      used.add(index);
      hits.push(...range(nameWords[index].at, word.length));
      spread += index;
      return true;
    });
    if (all) return { tier: 2, spread, hits };
  }

  // 3. It appears somewhere in the name.
  const at = lower.indexOf(typed);
  if (at >= 0) return { tier: 3, spread: at, hits: range(at, typed.length) };

  // 4. Its letters appear in the name in order - each word typed starting at
  //    the start of a word of the name where one is ahead, and each letter
  //    after it right after the one before, or else at a word start, so
  //    "sw app" lights up SoftWare - APPlication rather than the first W, A
  //    and P it comes to. If that runs out of name, simply the first of each.
  if (!typedWords.length) return null;
  const hits = lettersInOrder(lower, typedWords, true) || lettersInOrder(lower, typedWords, false);
  if (!hits) return null;
  // How far in the match ends: tight, and near the start of the name, first.
  return { tier: 4, spread: hits[hits.length - 1], hits };
}

// Where each letter of `words` falls in `lower`, in order, or null if they do
// not all. With `wordStarts`, as described under tier 4 above.
function lettersInOrder(lower, words, wordStarts) {
  const isWordStart = (i) => i === 0 || !/[a-z0-9]/.test(lower[i - 1]);
  const hits = [];
  let from = 0;
  for (const word of words) {
    [...word].forEach((letter, position) => {
      if (from < 0) return;
      let index = lower.indexOf(letter, from);
      if (index >= 0 && wordStarts && (position === 0 || index !== from)) {
        for (let i = index; i < lower.length; i++) {
          if (lower[i] === letter && isWordStart(i)) {
            index = i;
            break;
          }
        }
      }
      if (index < 0) {
        from = -1;
        return;
      }
      hits.push(index);
      from = index + 1;
    });
    if (from < 0) return null;
  }
  return hits;
}

// `name` cut into runs of matched and unmatched letters.
function industryParts(name, hits) {
  const marked = new Set(hits);
  const parts = [];
  for (let i = 0; i < name.length; i++) {
    const hit = marked.has(i);
    const last = parts[parts.length - 1];
    if (last && last.hit === hit) last.text += name[i];
    else parts.push({ text: name[i], hit });
  }
  return parts;
}

// For tests run under Node; the page uses the globals above.
if (typeof module !== 'undefined') module.exports = { matchIndustry, rankIndustries, industryParts };
