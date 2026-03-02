import socket
socket.setdefaulttimeout(60)  # seconds

import time
import pandas as pd
from collections import defaultdict
from Bio import Entrez, SeqIO
from tqdm import tqdm
from io import StringIO

# =========================
# CONFIG
# =========================
Entrez.email = "[EMAIL_ADDRESS]"
RATE_LIMIT = 0.4
BATCH_SIZE = 10
FLANK = 500          # bp to add upstream & downstream (set 0 for exact region)

CSV_FILE = "CSV FILE NAME"
OUT_FASTA = "OUTPUT FASTA FILE NAME"
SKIPPED_REPORT = "OUTPUT SKIPPED REPORT FILE NAME"

# =========================
# LOAD CSV
# =========================
df = pd.read_csv(CSV_FILE)

required_cols = {"seqname", "start", "end"}
missing_cols = required_cols - set(df.columns)
if missing_cols:
    raise ValueError(f"Missing columns in CSV: {missing_cols}")

# Fill optional columns with defaults
for col, default in [("Sense", "+"), ("Family", "NA"), ("Genus", "NA"), ("Species", "NA")]:
    if col not in df.columns:
        df[col] = default

# =========================
# CLEAN CONTIG IDS
# =========================
df["clean_seqname"] = (
    df["seqname"]
    .astype(str)
    .str.split("|")
    .str[0]
    .str.strip()
)

# =========================
# GROUP REGIONS
# =========================
regions = defaultdict(list)
for idx, row in df.iterrows():
    regions[row["clean_seqname"]].append((idx, row))

contigs = list(regions.keys())

print(f"Total contigs  : {len(contigs)}")
print(f"Total regions : {len(df)}")

# =========================
# DOWNLOAD CONTIGS
# =========================
contig_sequences = {}

for i in tqdm(range(0, len(contigs), BATCH_SIZE), desc="Downloading contigs"):
    batch = contigs[i:i + BATCH_SIZE]

    try:
        print(
            f"→ Fetching batch "
            f"{i // BATCH_SIZE + 1}/"
            f"{(len(contigs) + BATCH_SIZE - 1) // BATCH_SIZE}"
        )

        handle = Entrez.efetch(
            db="nuccore",
            id=",".join(batch),
            rettype="fasta",
            retmode="text"
        )

        text = handle.read().strip()
        handle.close()

        if not text:
            raise RuntimeError("Empty FASTA returned by NCBI")

        for record in SeqIO.parse(StringIO(text), "fasta"):
            record_id = record.id.split()[0]
            contig_sequences[record_id] = record.seq

    except Exception as e:
        print(f"❌ Batch failed: {batch}")
        print(f"   Reason: {e}")

    time.sleep(RATE_LIMIT)

print(f"Downloaded contigs: {len(contig_sequences)}")

# =========================
# EXTRACT REGIONS
# =========================
written = 0
skipped_rows = []

with open(OUT_FASTA, "w") as out:
    for contig, rows in tqdm(regions.items(), desc="Extracting regions"):

        if contig not in contig_sequences:
            for idx, row in rows:
                skipped_item = row.to_dict()
                skipped_item["reason"] = "missing_contig"
                skipped_rows.append(skipped_item)
            continue

        full_seq = contig_sequences[contig]
        seq_len = len(full_seq)

        for idx, row in rows:
            orig_start = int(row["start"]) - 1   # 0-based
            orig_end = int(row["end"])

            if orig_start < 0 or orig_end > seq_len or orig_start >= orig_end:
                skipped_item = row.to_dict()
                skipped_item["reason"] = "invalid_coordinates"
                skipped_item["contig_length"] = seq_len
                skipped_rows.append(skipped_item)
                continue

            # Apply flanking region (clamped to contig boundaries)
            start = max(0, orig_start - FLANK)
            end = min(seq_len, orig_end + FLANK)

            seq = full_seq[start:end]

            if str(row["Sense"]).strip() == "-":
                seq = seq.reverse_complement()

            # Build header — include flank info when flanking is active
            if FLANK > 0:
                header = (
                    f"{contig}:{start + 1}-{end}|"
                    f"flank_{FLANK}|"
                    f"{row['Family']}|{row['Genus']}|{row['Species']}"
                )
            else:
                header = (
                    f"{contig}:{row['start']}-{row['end']}|"
                    f"{row['Family']}|{row['Genus']}|{row['Species']}"
                )

            out.write(f">{header}\n{seq}\n")
            written += 1

# =========================
# FINAL REPORT
# =========================
print("=================================")
print(f"Total CSV rows      : {len(df)}")
print(f"Sequences written   : {written}")
print(f"Rows skipped        : {len(skipped_rows)}")

if skipped_rows:
    skipped_df = pd.DataFrame(skipped_rows)
    skipped_df.to_csv(SKIPPED_REPORT, index=False)

    print("\nSkip reasons breakdown:")
    print(skipped_df["reason"].value_counts())

    print(f"\nDetailed skipped rows saved to: {SKIPPED_REPORT}")

print("=================================")