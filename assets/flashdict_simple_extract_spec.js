function createSpec() {
  return {
    name: "learner_entry",
    specVersion: 3,
    mode: "block",
    entry: ".fd-dict.entry",
    globalHeader: ".fd-dict.entry > .entry-header",
    sectionHeader: ".lexeme > .lexeme-header",
    topSense: {
      selector: ".lexeme > .sense, .lexeme > .tier-panel > .sense, .lexeme > .sense-group > .sense",
      exportAncestors: [".sense-group", ".lexeme", ".fd-dict"],
      exportUpTo: ".fd-dict"
    },
    phraseBlock: ".expression",
    phraseHeader: {selector: ":scope > .expression-header", key: "expression"},
    phraseSense: {
      selector: ":scope > .sense, :scope > .tier-panel > .sense, :scope > .sense-group > .sense",
      exportAncestors: [".sense-group", ".expression", ".expressions", ".lexeme", ".fd-dict"],
      exportUpTo: ".fd-dict"
    },
    classMap: {
      ".def-en": "flashdict-def-en",
      ".explanation-en": "flashdict-explanation-en",
      ".def-zh": "flashdict-def-zh-cn",
      ".ex-en": "flashdict-example-en",
      ".ex-zh": "flashdict-example-zh-cn"
    }
  };
}
