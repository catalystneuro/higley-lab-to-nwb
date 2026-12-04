from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal
from warnings import warn

import numpy as np
import tifffile
from natsort import natsorted
from roiextractors.imagingextractor import ImagingExtractor
from roiextractors.multiimagingextractor import MultiImagingExtractor


class MesoscopicImagingMultiTiffStackExtractor(MultiImagingExtractor):
    """One excitation channel of a set of multi-frame TIFF files whose frames cycle through the channels."""

    extractor_name = "MesoscopicImagingMultiTiffStackExtractor"

    def __init__(
        self,
        folder_path: str | Path,
        file_pattern: str,
        number_of_channels: int,
        channel_first_frame_index: int,
        sampling_frequency: float,
    ) -> None:
        """
        Parameters
        ----------
        folder_path : str or Path
            Path to the folder containing the TIFF files.
        file_pattern : str
            Pattern for the TIFF files to read, see pathlib.Path.glob.
        number_of_channels : int
            Number of channels alternating in the acquisition cycle.
        channel_first_frame_index : int
            The frame index of the first acquisition of the desired channel.
        sampling_frequency : float
            The frame rate of one channel, in Hz.
        """
        self.folder_path = Path(folder_path)
        file_paths = natsorted(self.folder_path.glob(file_pattern))
        imaging_extractors = [
            MesoscopicImagingTiffStackExtractor(
                file_path=file_path,
                number_of_channels=number_of_channels,
                channel_first_frame_index=channel_first_frame_index,
                sampling_frequency=sampling_frequency,
            )
            for file_path in file_paths
        ]
        super().__init__(imaging_extractors=imaging_extractors)


class MesoscopicImagingTiffStackExtractor(ImagingExtractor):
    """One excitation channel of a multi-frame TIFF file whose frames cycle through the channels.

    The frames are stored round-robin: the first frame of each channel, then the second frame of each channel, etc.
    """

    extractor_name = "MesoscopicImagingTiffStackExtractor"

    def __init__(
        self,
        file_path: str | Path,
        number_of_channels: int,
        channel_first_frame_index: int,
        sampling_frequency: float,
    ) -> None:
        super().__init__()
        self.file_path = Path(file_path)
        self._sampling_frequency = sampling_frequency
        self._num_channels = number_of_channels
        self.channel_first_frame_index = channel_first_frame_index

        try:
            self._raw_video = tifffile.memmap(self.file_path, mode="r")
        except ValueError:
            warn(f"Could not memory-map {self.file_path}; reading it into memory.")
            with tifffile.TiffFile(self.file_path) as tif:
                self._raw_video = tif.asarray()

        if self._raw_video.ndim != 3:
            raise NotImplementedError("Only 3D (frames, rows, columns) TIFF data is supported.")
        total_num_frames, self._num_rows, self._num_columns = self._raw_video.shape
        self._num_samples = len(range(channel_first_frame_index, total_num_frames, number_of_channels))

    def get_series(self, start_sample: int | None = None, end_sample: int | None = None) -> np.ndarray:
        start_sample = 0 if start_sample is None else start_sample
        end_sample = self._num_samples if end_sample is None else end_sample
        raw_start = start_sample * self._num_channels + self.channel_first_frame_index
        raw_end = (end_sample - 1) * self._num_channels + self.channel_first_frame_index + 1
        return np.asarray(self._raw_video[raw_start : raw_end : self._num_channels])

    def get_image_shape(self) -> tuple[int, int]:
        return (self._num_rows, self._num_columns)

    def get_num_samples(self) -> int:
        return self._num_samples

    def get_sampling_frequency(self) -> float:
        return self._sampling_frequency

    def get_dtype(self) -> np.dtype:
        return self._raw_video.dtype

    def get_native_timestamps(self, start_sample: int | None = None, end_sample: int | None = None) -> None:
        return None


class MesoscopicImagingMultiTiffSingleFrameExtractor(ImagingExtractor):
    """One excitation channel and one camera of a folder of single-frame TIFF files.

    The files cycle through the excitation channels. Each frame holds the two cameras side by side, 512 columns
    each; `frame_side` picks one. Frames are transposed so that they are (rows, columns) of the camera.
    """

    extractor_name = "MesoscopicImagingMultiTiffSingleFrameExtractor"

    def __init__(
        self,
        folder_path: str | Path,
        number_of_channels: int,
        channel_first_frame_index: int,
        sampling_frequency: float,
        frame_side: Literal["left", "right"] = "left",
        file_pattern: str = "",
        num_frames: int | None = None,
    ) -> None:
        """
        Parameters
        ----------
        folder_path : str or Path
            Path to the folder containing the TIFF files.
        number_of_channels : int
            Number of channels alternating in the acquisition cycle.
        channel_first_frame_index : int
            The frame index of the first acquisition of the desired channel.
        sampling_frequency : float
            The frame rate of one channel, in Hz.
        frame_side : {"left", "right"}
            The half of the frame to keep.
        file_pattern : str
            The prefix of the TIFF file names.
        num_frames : int, optional
            Keep only the first num_frames frames of the channel. All frames by default.
        """
        if frame_side not in ("left", "right"):
            raise ValueError("frame_side must be either 'left' or 'right'.")
        super().__init__()
        tiff_file_paths = natsorted(Path(folder_path).glob(file_pattern + "*.tif"))
        self._selected_tiff_file_paths = tiff_file_paths[channel_first_frame_index::number_of_channels]
        if num_frames is not None:
            if num_frames > len(self._selected_tiff_file_paths):
                raise ValueError(
                    f"num_frames ({num_frames}) is more than the {len(self._selected_tiff_file_paths)} frames "
                    f"of the channel."
                )
            self._selected_tiff_file_paths = self._selected_tiff_file_paths[:num_frames]
        self._num_samples = len(self._selected_tiff_file_paths)
        self.frame_side = frame_side
        self._sampling_frequency = sampling_frequency
        self._columns = slice(None, 512) if frame_side == "left" else slice(512, None)

        # Every file is read with a single read() and the pixels are taken at the offset of the first file, which is
        # much faster than opening each file with tifffile. Each file must have the first file's header and size.
        first_file_path = self._selected_tiff_file_paths[0]
        with tifffile.TiffFile(first_file_path) as tif:
            page = tif.pages[0]
            if page.compression != 1 or len(page.dataoffsets) != 1 or page.ndim != 2:
                raise ValueError(f"{first_file_path} is not a single uncompressed 2D frame stored in one strip.")
            self._data_offset = page.dataoffsets[0]
            self._frame_shape = page.shape
            self._dtype = page.dtype
        first_file_bytes = Path(first_file_path).read_bytes()
        self._header = first_file_bytes[:8]
        self._file_size = len(first_file_bytes)
        self._read_pool = ThreadPoolExecutor(max_workers=8)
        # The next buffer is read in the background while the current one is compressed and written
        self._prefetch_pool = ThreadPoolExecutor(max_workers=1)
        self._prefetched = None  # (start_sample, end_sample, future)

    def _read_frame(self, file_path: Path) -> np.ndarray:
        with open(file_path, "rb") as file:
            file_bytes = file.read()
        if len(file_bytes) != self._file_size or file_bytes[:8] != self._header:
            raise ValueError(f"{file_path} does not have the header and size of the first TIFF file of the channel.")
        num_pixels = self._frame_shape[0] * self._frame_shape[1]
        frame = np.frombuffer(file_bytes, dtype=self._dtype, count=num_pixels, offset=self._data_offset)
        return frame.reshape(self._frame_shape)[:, self._columns]

    def _read_frames(self, start_sample: int, end_sample: int) -> np.ndarray:
        frames = list(self._read_pool.map(self._read_frame, self._selected_tiff_file_paths[start_sample:end_sample]))
        return np.stack(frames).transpose((0, 2, 1))

    def get_series(self, start_sample: int | None = None, end_sample: int | None = None) -> np.ndarray:
        start_sample = 0 if start_sample is None else start_sample
        end_sample = self._num_samples if end_sample is None else end_sample
        if self._prefetched is not None and self._prefetched[:2] == (start_sample, end_sample):
            video = self._prefetched[2].result()
        else:
            video = self._read_frames(start_sample, end_sample)
        self._prefetched = None
        # Prefetch only when reading buffers, not for single frames
        if end_sample < self._num_samples and end_sample - start_sample > 2:
            next_end_sample = min(end_sample + (end_sample - start_sample), self._num_samples)
            future = self._prefetch_pool.submit(self._read_frames, end_sample, next_end_sample)
            self._prefetched = (end_sample, next_end_sample, future)
        return video

    def get_image_shape(self) -> tuple[int, int]:
        return (len(range(self._frame_shape[1])[self._columns]), self._frame_shape[0])

    def get_num_samples(self) -> int:
        return self._num_samples

    def get_sampling_frequency(self) -> float:
        return self._sampling_frequency

    def get_dtype(self) -> np.dtype:
        return np.dtype(self._dtype)

    def get_native_timestamps(self, start_sample: int | None = None, end_sample: int | None = None) -> None:
        return None
