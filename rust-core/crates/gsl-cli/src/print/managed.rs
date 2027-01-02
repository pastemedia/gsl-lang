//! ICC-based RGB artwork and CMYK output intent. Only an explicit PDF/X-4
//! request adds the identification metadata.
use super::{Name, Pdf, Ref};
use chrono::{DateTime, Datelike, Timelike, Utc};
use gsl_gir::icc::Profiles;
use pdf_writer::{
    types::{OutputIntentSubtype, TrappingStatus},
    Date, TextStr,
};
use std::time::SystemTime;

pub(super) fn setup(
    pdf: &mut Pdf,
    alloc: &mut Ref,
    (catalog, pages, outlines): (Ref, Ref, Option<Ref>),
    profiles: &Profiles,
    title: &str,
    layout: Option<&super::impose::Plan>,
    facing: bool,
) {
    let output = profiles.output.as_ref().map(|(bytes, name)| {
        let r = alloc.bump();
        pdf.icc_profile(r, bytes).n(4).alternate().device_cmyk();
        (r, name)
    });
    let metadata = profiles.pdfx.then(|| {
        pdf.set_version(1, 6);
        let now: DateTime<Utc> = SystemTime::now().into();
        let date = Date::new(now.year() as u16)
            .month(now.month() as u8)
            .day(now.day() as u8)
            .hour(now.hour() as u8)
            .minute(now.minute() as u8)
            .second(now.second() as u8)
            .utc_offset_hour(0);
        pdf.document_info(alloc.bump())
            .title(TextStr(title))
            .creation_date(date)
            .modified_date(date)
            .trapped(TrappingStatus::NotTrapped)
            .pair(Name(b"GTS_PDFXVersion"), TextStr("PDF/X-4"));
        let title = title
            .replace('&', "&amp;")
            .replace('<', "&lt;")
            .replace('>', "&gt;");
        let stamp = now.format("%Y-%m-%dT%H:%M:%SZ");
        let xml = format!(
            r#"<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
<rdf:Description rdf:about="" xmlns:pdfxid="http://www.npes.org/pdfx/ns/id/"
 xmlns:pdf="http://ns.adobe.com/pdf/1.3/" xmlns:xmp="http://ns.adobe.com/xap/1.0/"
 xmlns:dc="http://purl.org/dc/elements/1.1/">
<pdfxid:GTS_PDFXVersion>PDF/X-4</pdfxid:GTS_PDFXVersion><pdf:Trapped>False</pdf:Trapped>
<xmp:CreateDate>{stamp}</xmp:CreateDate><xmp:ModifyDate>{stamp}</xmp:ModifyDate>
<dc:title><rdf:Alt><rdf:li xml:lang="x-default">{title}</rdf:li></rdf:Alt></dc:title>
</rdf:Description></rdf:RDF></x:xmpmeta>
<?xpacket end="w"?>"#
        );
        let r = alloc.bump();
        pdf.metadata(r, xml.as_bytes());
        r
    });
    let mut cat = pdf.catalog(catalog);
    cat.pages(pages);
    if facing {
        cat.page_layout(pdf_writer::types::PageLayout::TwoPageRight);
    }
    if let Some(root) = outlines {
        cat.outlines(root);
    }
    if let Some(plan) = layout {
        plan.preferences(&mut cat, profiles.pdfx);
    }
    if let Some(meta) = metadata {
        cat.metadata(meta);
    }
    if let Some((profile, name)) = output {
        cat.output_intents()
            .push()
            .subtype(OutputIntentSubtype::PDFX)
            .output_condition_identifier(TextStr("Custom"))
            .output_condition(TextStr(name))
            .info(TextStr(name))
            .dest_output_profile(profile);
    }
}
