"""Convert every Lohani 2022 session, then run NWB Inspector on the output."""

from pathlib import Path

from nwbinspector import format_messages, inspect_all, save_report

from higley_lab_to_nwb.lohani_2022.lohani_2022_convert_session import session_to_nwb

root_path = Path("H:/")
data_dir_path = root_path / "Higley-CN-data-share"
# Written to another drive than the source data, which is about 1.7x faster than reading and writing on H:
output_dir_path = Path("E:/Higley-conversion_nwb")
allen_parcels_file_path = data_dir_path / "parcells_updated121519.mat"
stub_test = False
verbose = True

# The raw session folders, named "{date}_{subject_id}_{session_type}", are at the top of the data share
session_folder_paths = sorted(data_dir_path.glob("[0-9]" * 8 + "_grabAM*"))
for folder_path in session_folder_paths:
    session_id = folder_path.name
    _, subject_id, _ = session_id.split("_", 2)
    if verbose:
        print("-" * 80)
        print(f"Converting session {session_id}")
    session_to_nwb(
        folder_path=folder_path,
        parcellation_folder_path=data_dir_path
        / "Lohani Parcellated Data"
        / subject_id.replace("AM", "")
        / "imaging with 575 excitation"
        / session_id,
        output_dir_path=output_dir_path,
        session_id=session_id,
        allen_parcels_file_path=allen_parcels_file_path,
        stub_test=stub_test,
        verbose=verbose,
    )

nwb_dir_path = output_dir_path / "nwb_stub" if stub_test else output_dir_path
results = list(inspect_all(path=nwb_dir_path))
save_report(
    report_file_path=nwb_dir_path / "inspector_result.txt",
    formatted_messages=format_messages(results, levels=["importance", "file_path"]),
    overwrite=True,
)
