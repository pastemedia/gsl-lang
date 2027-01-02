//! Resolve artwork styles before component substitution and adaptive layout.
use super::*;

impl Definitions {
    pub(crate) fn rule(&mut self, p: &mut Parser) -> Result<bool, String> {
        if !matches!(p.peek().kind, TokenKind::Ident | TokenKind::ColorHex)
            || p.tokens.get(p.pos + 1).map(|t| &t.kind) != Some(&TokenKind::LBrace)
        {
            return Ok(false);
        }
        let rule = p.parse_node()?;
        if matches!(rule.kind.as_str(), "." | "#") || !rule.children.is_empty() {
            return Err("Expected a style selector and declarations".into());
        }
        self.rules
            .entry(rule.kind)
            .or_default()
            .push((self.order, rule.props));
        self.order += 1;
        Ok(true)
    }

    pub(super) fn style(&self, node: &mut NodeAst) -> Result<(), String> {
        if self.rules.is_empty() {
            return Ok(());
        }
        let mut selectors = HashSet::from([node.kind.clone(), format!("#{}", node.id)]);
        if let Some(class) = node.props.iter().find(|p| p.key == "class") {
            for token in tokenize(&class.value)? {
                if matches!(token.kind, TokenKind::String | TokenKind::Ident) {
                    for name in token.lexeme.split_whitespace() {
                        selectors.insert(format!(".{name}"));
                    }
                }
            }
        }
        let mut rules = vec![];
        for selector in selectors {
            let specificity = match selector.as_bytes().first() {
                Some(b'#') => 2,
                Some(b'.') => 1,
                _ => 0,
            };
            if let Some(matches) = self.rules.get(&selector) {
                for (index, props) in matches {
                    rules.push((specificity, *index, props));
                }
            }
        }
        rules.sort_unstable_by_key(|(priority, i, _)| (*priority, *i));
        let mut additions = vec![];
        let mut seen: HashSet<_> = node.props.iter().map(|p| p.key.as_str()).collect();
        for (_, _, props) in rules.into_iter().rev() {
            for prop in props.iter().rev() {
                if seen.insert(&prop.key) {
                    additions.push(prop.clone());
                }
            }
        }
        node.props.extend(additions.into_iter().rev());
        Ok(())
    }
}
