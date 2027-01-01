"""
Creates one small sample file of each type in documents/, so Step 5 has
something to read. Run once:  .venv\\Scripts\\python learning\\make_samples.py
You can also drop your own files into documents/ instead.
"""

import shutil
from pathlib import Path

folder = Path(__file__).parent / "documents"
folder.mkdir(exist_ok=True)

# .txt: the physics notes from Step 1
shutil.copy(Path(__file__).parent / "sample_notes.txt", folder / "physics_notes.txt")

# .txt: a long, messy lecture transcript (no headings, topics jump) for testing chunking strategies
shutil.copy(Path(__file__).parent / "lecture_transcript.txt", folder / "lecture_transcript.txt")

# .md
(folder / "chemistry.md").write_text(
    "# Chemistry Notes\n\n## Atoms\nAn atom has a nucleus of protons and neutrons, "
    "with electrons around it. The atomic number is the number of protons.\n\n"
    "## Acids and bases\nAcids have a pH below 7 and bases have a pH above 7. "
    "Pure water is neutral, with a pH of 7.\n", encoding="utf-8")

# .pdf (2 pages)
from fpdf import FPDF
pdf = FPDF()
pdf.set_font("Helvetica", size=12)
pdf.add_page()
pdf.multi_cell(0, 8, "Biology Notes - Page 1\n\nPhotosynthesis is how plants make food. "
               "Using sunlight, they turn carbon dioxide and water into glucose and oxygen. "
               "It happens in the chloroplasts, which contain the green pigment chlorophyll.")
pdf.add_page()
pdf.multi_cell(0, 8, "Biology Notes - Page 2\n\nRespiration is the opposite process: cells break down "
               "glucose with oxygen to release energy, producing carbon dioxide and water.")
pdf.output(str(folder / "biology.pdf"))

# .docx (paragraphs + a table)
import docx
d = docx.Document()
d.add_heading("Exam Timetable", level=1)
d.add_paragraph("All exams start at 10:00 in the main hall. Bring a calculator for maths and physics.")
table = d.add_table(rows=1, cols=3)
for cell, text in zip(table.rows[0].cells, ["Subject", "Date", "Duration"]):
    cell.text = text
for row in [("Physics", "12 Jan", "2 hours"), ("Chemistry", "14 Jan", "90 minutes"), ("Biology", "16 Jan", "2 hours")]:
    for cell, text in zip(table.add_row().cells, row):
        cell.text = text
d.save(folder / "exam_timetable.docx")

# .pptx (2 slides, with speaker notes)
from pptx import Presentation
p = Presentation()
for title, body, notes in [
    ("Study Tips", "Use active recall and spaced repetition.",
     "Active recall means testing yourself instead of re-reading. Spaced repetition means reviewing at growing intervals."),
    ("Exam Day", "Sleep well. Read every question twice.",
     "Start with the questions you find easiest to build confidence."),
]:
    slide = p.slides.add_slide(p.slide_layouts[1])
    slide.shapes.title.text = title
    slide.placeholders[1].text = body
    slide.notes_slide.notes_text_frame.text = notes
p.save(folder / "study_tips.pptx")

# .xlsx (a marks sheet)
import openpyxl
wb = openpyxl.Workbook()
ws = wb.active
ws.title = "Marks"
ws.append(["Name", "Subject", "Marks"])
for row in [("Asha", "Physics", 82), ("Ravi", "Physics", 74), ("Asha", "Chemistry", 91), ("Meera", "Biology", 88)]:
    ws.append(row)
wb.save(folder / "marks.xlsx")

print("Created sample files in", folder)
for f in sorted(folder.iterdir()):
    print("  ", f.name)
