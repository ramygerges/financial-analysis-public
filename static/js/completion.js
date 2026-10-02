/*
 * The completion marks on a framework section page (completion_mark in
 * templates/_macros.html), kept in step with the page as it is edited: a
 * question's as its prompt or answer is saved or emptied, and its heading's
 * and the section's as questions and headings are added, removed and saved.
 *
 * The same rule as the server's (app/models.py), worked out again from the
 * page rather than asked for. On the template a question is complete once it
 * has a prompt - its prompt box carries `data-prompt-filled` while it does. On
 * a business analysis, whose answer boxes are marked `data-answer`, it needs an
 * answer as well: empty until it is answered - the box carries
 * `data-answer-filled` once one is saved - and in progress while it has an
 * answer but no prompt. A heading, or the section, is complete once everything
 * under it is, empty while nothing under it has been started - or there is
 * nothing under it at all - and in progress in between.
 *
 * Every mark is worked out afresh whenever a prompt or an answer is saved or
 * emptied, or a question or a heading comes or goes. That is a few dozen
 * elements, so it is not worth finding the ones that changed.
 */

function rolledUp(statuses) {
  if (statuses.length && statuses.every((status) => status === 'complete')) return 'complete';
  if (statuses.every((status) => status === 'empty')) return 'empty';
  return 'in-progress';
}

function questionStatus(question) {
  const prompted = Boolean(question.querySelector('[data-prompt-filled]'));
  const answer = question.querySelector('[data-answer]');
  if (!answer) return prompted ? 'complete' : 'empty';
  if (!answer.hasAttribute('data-answer-filled')) return 'empty';
  return prompted ? 'complete' : 'in-progress';
}

// Shows `status` on the mark, and hands it back for the level above to count.
function setMark(mark, status) {
  if (mark && mark.dataset.status !== status) mark.dataset.status = status;
  return status;
}

function refreshCompletion() {
  const headings = [...document.querySelectorAll('[data-heading]')].map((heading) => {
    const questions = [...heading.querySelectorAll('[data-question]')].map((question) =>
      setMark(question.querySelector('[data-completion="question"]'), questionStatus(question)),
    );
    return setMark(heading.querySelector('[data-completion="heading"]'), rolledUp(questions));
  });
  setMark(document.querySelector('[data-completion="section"]'), rolledUp(headings));
}

// A question or heading added (htmx), removed (htmx) or moved (reorder.js) -
// rather than the text Alpine swaps in and out all over the page.
function addsOrRemovesParts(record) {
  return [...record.addedNodes, ...record.removedNodes].some(
    (node) => node.nodeType === Node.ELEMENT_NODE && node.matches('[data-heading], [data-question]'),
  );
}

new MutationObserver((records) => {
  if (records.some((record) => record.type === 'attributes' || addsOrRemovesParts(record))) refreshCompletion();
}).observe(document.body, {
  subtree: true,
  childList: true,
  attributes: true,
  attributeFilter: ['data-prompt-filled', 'data-answer-filled'],
});
