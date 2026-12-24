import { columnName, namesIn } from "./ai.js";
import { changed } from "./tools.js";

/** The kinds of answer a question can have, in the words people see. */
export const ANSWERS = [
  ["string", "Text"],
  ["number", "A number"],
  ["bool", "Yes or no"],
  ["date", "A date"],
  ["list", "A list"],
];
export const MOST = 5;
export const blank = () => ({ prompt: "", value_type: "string", name: "" });

/** What the form shows for a saved web question. */
export const webForm = (saved) => ({
  name: saved.name,
  prompt: saved.prompt,
  input_field: saved.input_field,
  value_type: saved.answers ? "string" : saved.value_type,
  several: !!saved.answers,
  // A saved answer keeps its name, because a column already shows it.
  answers: saved.answers?.map((a) => ({ ...a, saved: true })) || [
    blank(),
    blank(),
  ],
  checker: !!saved.checker,
  provider: saved.provider || "",
  model: saved.model || "",
});

function named(text, what) {
  const name = columnName(text);
  if (!name) throw new Error(`Start ${what} with a letter.`);
  return name;
}

/** Turn the form into a request. Throws a message to show the person. */
export function buildWeb(form, columns, saved) {
  const answers = form.several
    ? form.answers.map((a) => ({
        name: a.saved ? a.name : named(a.name, "each column name"),
        prompt: a.prompt.trim(),
        value_type: a.value_type,
      }))
    : [];
  const text = [form.prompt, ...answers.map((a) => a.prompt)].join("\n");
  const unknown = namesIn(text).find((name) => !columns.includes(name));
  if (unknown) throw new Error(`There is no column called “${unknown}”.`);
  const name = saved?.name || named(form.name, "the column name");
  const names = [name, ...answers.map((a) => a.name)];
  const twice = names.find((n, i) => names.indexOf(n) !== i);
  if (twice) throw new Error(`Use the name “${twice}” only once.`);
  const body = changed(
    { ...saved, name, source: "web" },
    {
      prompt: form.prompt.trim(),
      input_field: form.input_field,
      checker: form.checker,
    },
  );
  delete body.answers;
  delete body.value_type;
  if (form.several) body.answers = answers;
  else body.value_type = form.value_type;
  for (const key of ["provider", "model"]) {
    if (form[key].trim()) body[key] = form[key].trim();
    else delete body[key];
  }
  return body;
}
