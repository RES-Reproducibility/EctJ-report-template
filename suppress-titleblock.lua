function Meta(meta)
  if quarto.doc.is_format("docx") or quarto.doc.is_format("typst") then
    meta.title = pandoc.MetaString("")
    meta.date = pandoc.MetaString("")
  end
  return meta
end
