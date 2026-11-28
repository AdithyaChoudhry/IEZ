"""
Process Data Management: requisitions generated from the Standard Process DB template, and consolidation of the completed files
into a project's Master Process DB.

    template.py      the internal template: schema, instrument profiles and column mapping (validated, nothing hard-coded)
    instruments.py   the physical instruments of an IODB, their standard columns A-N and their profile
    workbook.py      writes PROCESS_DB workbooks and reads completed ones
    consolidate.py   compares completed values with the master values and checks what may be applied
"""
