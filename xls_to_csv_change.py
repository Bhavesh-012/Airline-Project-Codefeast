import csv
import os
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile


def column_index(reference):
	letters = re.match(r"[A-Z]+", reference).group(0)
	index = 0
	for letter in letters:
		index = index * 26 + ord(letter) - ord("A") + 1
	return index - 1


input_path = "data/AUS.xlsx"
output_path = "data/raw/AUS.csv"
ns = {
	"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
	"rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
	"pkg": "http://schemas.openxmlformats.org/package/2006/relationships",
}

with zipfile.ZipFile(input_path) as workbook:
	workbook_xml = ET.fromstring(workbook.read("xl/workbook.xml"))
	sheet = workbook_xml.find("main:sheets/main:sheet", ns)
	relationship_id = sheet.attrib[f"{{{ns['rel']}}}id"]

	relationships = ET.fromstring(workbook.read("xl/_rels/workbook.xml.rels"))
	target = next(
		relation.attrib["Target"]
		for relation in relationships.findall("pkg:Relationship", ns)
		if relation.attrib["Id"] == relationship_id
	)
	sheet_path = posixpath.normpath(posixpath.join("xl", target))

	shared_strings = []
	if "xl/sharedStrings.xml" in workbook.namelist():
		strings_xml = ET.fromstring(workbook.read("xl/sharedStrings.xml"))
		shared_strings = [
			"".join(text.text or "" for text in item.findall(".//main:t", ns))
			for item in strings_xml.findall("main:si", ns)
		]

	sheet_xml = ET.fromstring(workbook.read(sheet_path))
	rows = []
	for row_element in sheet_xml.findall(".//main:sheetData/main:row", ns):
		row = []
		for cell in row_element.findall("main:c", ns):
			index = column_index(cell.attrib["r"])
			row.extend([""] * (index + 1 - len(row)))
			cell_type = cell.attrib.get("t")
			value_element = cell.find("main:v", ns)
			value = "" if value_element is None else value_element.text or ""
			if cell_type == "s" and value:
				value = shared_strings[int(value)]
			elif cell_type == "inlineStr":
				value = "".join(text.text or "" for text in cell.findall(".//main:t", ns))
			elif cell_type == "b":
				value = "TRUE" if value == "1" else "FALSE"
			row[index] = value
		rows.append(row)

os.makedirs(os.path.dirname(output_path), exist_ok=True)
width = max((len(row) for row in rows), default=0)
with open(output_path, "w", newline="", encoding="utf-8") as csv_file:
	writer = csv.writer(csv_file)
	writer.writerows(row + [""] * (width - len(row)) for row in rows)

print("Converted AUS.xlsx to data/raw/AUS.csv successfully.")