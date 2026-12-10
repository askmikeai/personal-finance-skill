// The one door every screen comes through.
//
// Python writes each screen as HTML (finlib/phone_page.py) and escapes anything a file could have put in it. This
// is a second check, for the day that escaping misses something. A screen is read apart from the page first, and
// it is shown only if every piece of it is one this page's screens are known to use. A screen holding anything
// else is not shown at all.
//
// The page's rules (the Content-Security-Policy in index.html) stop a script from running and a request from
// leaving. They cannot stop a link, or a tag that sends the browser to another address. This can: such a tag is
// not on the list, and a link has to be one of the addresses the program itself listed when it started
// (finlib/phone_page.py, links), so no link can carry anything off the page in its address.
//
// The list is plain JSON between its two marks: tests/test_phone.py reads it and checks every screen the program
// makes against it, so a new screen that needs a new piece fails a test before it fails on a phone.

// Every tag a screen may hold, and the attributes each may carry.
export const ALLOWED = /* allowed:start */ {
  "a": ["class", "href", "rel", "target"],
  "button": ["class", "data-busy", "data-cmd", "data-share", "data-share-title", "type"],
  "details": [],
  "div": ["class"],
  "fieldset": [],
  "footer": [],
  "form": ["data-busy", "data-cmd"],
  "h1": [],
  "h2": [],
  "h3": [],
  "header": [],
  "i": [],
  "input": ["accept", "checked", "multiple", "name", "type"],
  "label": ["class"],
  "legend": [],
  "li": ["title"],
  "option": ["selected", "value"],
  "p": ["class", "role"],
  "section": ["class", "id"],
  "select": ["name"],
  "span": ["class", "data-w"],
  "summary": [],
  "ul": ["class"]
} /* allowed:end */;

const HTML = document.documentElement.namespaceURI;   // the kind of tag this page itself is made of, and no other kind
const RULES = new Map(Object.entries(ALLOWED).map(([tag, attributes]) => [tag, new Set(attributes)]));

// A web address that can only be an ordinary https one, with no login written into it.
function https(value) {
  let url;
  try {
    url = new URL(value);
  } catch {
    return false;
  }
  return url.protocol === "https:" && !url.username && !url.password;
}

const one = (...values) => (value) => values.includes(value);
const like = (pattern) => (value) => pattern.test(value);
const command = like(/^[a-z_]{1,40}$/);
const field = like(/^(files|separate|(kind|sign):[0-9]{1,2})$/);

// What an attribute may say, where that matters.
const VALUES = new Map(Object.entries({
  "a.href": (value, links) => value === "NOTICE.txt" || (https(value) && links.has(value)),   // the page's one file of its own, or a listed address
  "a.rel": one("noopener noreferrer"),
  "a.target": one("_blank"),
  "button.data-cmd": command,
  "button.data-share": (value, links) => https(value) && links.has(value),
  "button.type": one("button", "submit"),
  "form.data-cmd": command,
  "input.name": field,
  "input.type": one("file", "checkbox"),
  "p.role": one("status"),
  "section.id": one("reread"),
  "select.name": field,
  "span.data-w": like(/^[0-9]{1,3}(\.[0-9]{1,6})?$/),
}));

// What a tag has to carry. A link always opens apart from this page and tells the other site nothing about it,
// a box to type in is never one of this page's, and a form always names the command it is for: the page sends
// a form to the program itself, and the browser is never left to send one anywhere.
const NEEDED = new Map(Object.entries({
  a: ["href", "rel", "target"],
  button: ["type"],
  form: ["data-cmd"],
  input: ["type"],
}));

// A form answers to the names of the boxes inside it before its own: with a box named "attributes" in it,
// form.attributes is that box. So nothing is asked of a piece of a screen by name. These are the browser's own
// readers, taken once, which no screen can stand in for.
const reader = (kind, name) => Object.getOwnPropertyDescriptor(kind.prototype, name).get;
const tagOf = reader(Element, "localName");
const kindOf = reader(Element, "namespaceURI");
const typeOf = reader(Node, "nodeType");
const { getAttributeNames, getAttribute, hasAttribute } = Element.prototype;

function known(element, links) {
  const tag = tagOf.call(element);
  const attributes = kindOf.call(element) === HTML ? RULES.get(tag) : undefined;
  if (!attributes) return false;
  for (const name of getAttributeNames.call(element)) {
    if (!attributes.has(name)) return false;
    const rule = VALUES.get(`${tag}.${name}`);
    if (rule && !rule(getAttribute.call(element, name), links)) return false;
  }
  return (NEEDED.get(tag) || []).every((name) => hasAttribute.call(element, name));
}

// The screen as nodes ready to be shown, or null when it holds anything no screen of this page uses.
// links: the outside addresses a screen may link to (a Set). With none given, a screen may link to none.
// Nothing in it is loaded, run or followed while it is being read: a template's contents are kept apart from the page.
export function screenFrom(html, links = new Set()) {
  if (typeof html !== "string" || !(links instanceof Set)) return null;
  try {
    const template = document.createElement("template");
    template.innerHTML = html;
    const walker = document.createTreeWalker(template.content, NodeFilter.SHOW_ALL);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const type = typeOf.call(node);
      if (type === Node.TEXT_NODE) continue;
      if (type !== Node.ELEMENT_NODE || !known(node, links)) return null;
    }
    return template.content;
  } catch {
    return null;   // a screen this could not read through is not shown either
  }
}
