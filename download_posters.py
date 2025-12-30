#!/usr/bin/env python3
"""
Download poster images from Poster House exhibition archive.
Scrapes all exhibition pages and downloads all poster images.
"""

import os
import re
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
from pathlib import Path


class PosterDownloader:
    def __init__(self, base_url="https://posterhouse.org/exhibition-archive/", output_dir="posters", delay=1.0):
        """
        Initialize the poster downloader.
        
        Args:
            base_url: URL of the exhibition archive page
            output_dir: Directory to save downloaded images
            delay: Delay between requests in seconds (for rate limiting)
        """
        self.base_url = base_url
        self.output_dir = Path(output_dir)
        self.delay = delay
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        })
        
        # Create output directory
        self.output_dir.mkdir(exist_ok=True)
        
        # Track downloaded files to handle duplicates
        self.downloaded_files = set()
        
    def sanitize_filename(self, name):
        """
        Sanitize exhibition name for use in filename.
        
        Args:
            name: Exhibition name string
            
        Returns:
            Sanitized filename-safe string
        """
        # Convert to lowercase
        name = name.lower()
        # Replace spaces and special characters with hyphens
        name = re.sub(r'[^\w\s-]', '', name)
        name = re.sub(r'[-\s]+', '-', name)
        # Remove leading/trailing hyphens
        name = name.strip('-')
        # Limit length
        if len(name) > 100:
            name = name[:100]
        return name
    
    def get_exhibition_links(self):
        """
        Fetch the archive page and extract all exhibition links.
        
        Returns:
            List of exhibition page URLs
        """
        print(f"Fetching exhibition archive page: {self.base_url}")
        try:
            response = self.session.get(self.base_url, timeout=30)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, 'html.parser')
            
            exhibition_links = set()
            
            # Find all links that point to exhibition pages
            for link in soup.find_all('a', href=True):
                href = link.get('href', '')
                # Look for exhibition URLs - must contain /exhibition/ and be a specific exhibition page
                if '/exhibition/' in href and href.count('/exhibition/') == 1:
                    # Filter out general pages like /exhibitions/ or /exhibition-sponsorship/
                    if not any(exclude in href.lower() for exclude in ['exhibitions/', 'exhibition-sponsorship', 'exhibition-archive']):
                        full_url = urljoin(self.base_url, href)
                        # Ensure it's a full URL and not the archive page
                        if full_url != self.base_url and 'exhibition-archive' not in full_url:
                            # Make sure it ends with /exhibition/... format
                            if '/exhibition/' in full_url:
                                exhibition_links.add(full_url)
            
            print(f"Found {len(exhibition_links)} exhibition links")
            return sorted(list(exhibition_links))
            
        except requests.RequestException as e:
            print(f"Error fetching archive page: {e}")
            return []
    
    def extract_images_from_page(self, url, soup):
        """
        Extract all image URLs from an exhibition page.
        
        Args:
            url: URL of the exhibition page
            soup: BeautifulSoup object of the page
            
        Returns:
            List of image URLs
        """
        image_urls = set()
        base_url = url
        
        # Priority 1: Find images with content-image class (poster images)
        for img in soup.find_all('img', class_=re.compile(r'content-image', re.I)):
            src = img.get('src')
            if src:
                img_url = urljoin(base_url, src)
                # Try to get full resolution version (remove size suffix like -1024x759)
                full_res_url = self.get_full_resolution_url(img_url)
                if self.is_valid_image_url(full_res_url):
                    image_urls.add(full_res_url)
                elif self.is_valid_image_url(img_url):
                    image_urls.add(img_url)
        
        # Priority 2: Find all img tags with src (but filter out logos, icons, etc.)
        for img in soup.find_all('img'):
            src = img.get('src')
            if not src:
                continue
            
            # Skip common non-poster images
            src_lower = src.lower()
            skip_keywords = ['logo', 'icon', 'avatar', 'button', 'badge', 'social', 'menu', 'header', 'footer']
            if any(keyword in src_lower for keyword in skip_keywords):
                continue
            
            # Skip very small images (likely icons)
            if any(size in src_lower for size in ['16x16', '32x32', '48x48', '64x64', '128x128']):
                continue
            
            img_url = urljoin(base_url, src)
            
            # Check if it's in wp-content/uploads (WordPress media library - likely posters)
            if '/wp-content/uploads/' in img_url:
                # Try to get full resolution version
                full_res_url = self.get_full_resolution_url(img_url)
                if self.is_valid_image_url(full_res_url):
                    image_urls.add(full_res_url)
                elif self.is_valid_image_url(img_url):
                    image_urls.add(img_url)
            elif self.is_valid_image_url(img_url):
                # Only add if it looks like a poster image
                if any(keyword in img_url.lower() for keyword in ['poster', 'exhibition', 'artwork', 'print']):
                    image_urls.add(img_url)
            
            # Check data-src (lazy loading)
            data_src = img.get('data-src')
            if data_src:
                data_url = urljoin(base_url, data_src)
                if '/wp-content/uploads/' in data_url:
                    full_res_url = self.get_full_resolution_url(data_url)
                    if self.is_valid_image_url(full_res_url):
                        image_urls.add(full_res_url)
                    elif self.is_valid_image_url(data_url):
                        image_urls.add(data_url)
            
            # Check data-lazy-src
            data_lazy = img.get('data-lazy-src')
            if data_lazy:
                lazy_url = urljoin(base_url, data_lazy)
                if '/wp-content/uploads/' in lazy_url:
                    full_res_url = self.get_full_resolution_url(lazy_url)
                    if self.is_valid_image_url(full_res_url):
                        image_urls.add(full_res_url)
                    elif self.is_valid_image_url(lazy_url):
                        image_urls.add(lazy_url)
        
        return list(image_urls)
    
    def get_full_resolution_url(self, url):
        """
        Try to get full resolution version of WordPress image URL.
        WordPress often adds size suffixes like -1024x759.jpg
        
        Args:
            url: Image URL with size suffix
            
        Returns:
            URL without size suffix (full resolution)
        """
        # Pattern: filename-1024x759.jpg -> filename.jpg
        pattern = r'-\d+x\d+(\.[a-z]+)$'
        full_res = re.sub(pattern, r'\1', url)
        return full_res
    
    def is_valid_image_url(self, url):
        """
        Check if URL is a valid image URL.
        
        Args:
            url: URL to check
            
        Returns:
            True if URL appears to be an image
        """
        # Skip data URLs and very small URLs
        if url.startswith('data:') or len(url) < 10:
            return False
        
        # Check for image extensions
        parsed = urlparse(url)
        path = parsed.path.lower()
        image_extensions = ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.svg', '.bmp', '.tiff']
        
        # Check if path ends with image extension
        if any(path.endswith(ext) for ext in image_extensions):
            return True
        
        # Check if URL contains image-related keywords (might be dynamic URLs)
        if any(keyword in url.lower() for keyword in ['image', 'img', 'photo', 'picture', 'poster']):
            return True
        
        return False
    
    def get_exhibition_name(self, soup, url):
        """
        Extract exhibition name from page.
        
        Args:
            soup: BeautifulSoup object of the page
            url: URL of the exhibition page
            
        Returns:
            Exhibition name string
        """
        # Try to find h1 tag
        h1 = soup.find('h1')
        if h1:
            return h1.get_text(strip=True)
        
        # Try title tag
        title = soup.find('title')
        if title:
            title_text = title.get_text(strip=True)
            # Remove common suffixes
            title_text = re.sub(r'\s*[-|]\s*Poster House.*$', '', title_text, flags=re.IGNORECASE)
            return title_text
        
        # Fallback: use URL
        parsed = urlparse(url)
        path = parsed.path.strip('/')
        if path:
            return path.split('/')[-1].replace('-', ' ')
        
        return "unknown-exhibition"
    
    def download_image(self, img_url, filename):
        """
        Download an image from URL.
        
        Args:
            img_url: URL of the image
            filename: Filename to save as
            
        Returns:
            True if successful, False otherwise
        """
        try:
            response = self.session.get(img_url, timeout=30, stream=True)
            response.raise_for_status()
            
            # Check if it's actually an image
            content_type = response.headers.get('content-type', '').lower()
            if not content_type.startswith('image/'):
                print(f"  Warning: {img_url} is not an image (content-type: {content_type})")
                return False
            
            filepath = self.output_dir / filename
            
            # Handle duplicate filenames
            counter = 1
            original_filepath = filepath
            while filepath.exists() or str(filepath) in self.downloaded_files:
                stem = original_filepath.stem
                suffix = original_filepath.suffix
                filepath = self.output_dir / f"{stem}-{counter:03d}{suffix}"
                counter += 1
            
            # Download and save
            with open(filepath, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    f.write(chunk)
            
            self.downloaded_files.add(str(filepath))
            return True
            
        except requests.RequestException as e:
            print(f"  Error downloading {img_url}: {e}")
            return False
        except Exception as e:
            print(f"  Unexpected error downloading {img_url}: {e}")
            return False
    
    def process_exhibition(self, exhibition_url):
        """
        Process a single exhibition page: extract images and download them.
        
        Args:
            exhibition_url: URL of the exhibition page
            
        Returns:
            Number of images successfully downloaded
        """
        print(f"\nProcessing: {exhibition_url}")
        
        try:
            response = self.session.get(exhibition_url, timeout=30)
            response.raise_for_status()
            soup = BeautifulSoup(response.text, 'html.parser')
            
            # Get exhibition name
            exhibition_name = self.get_exhibition_name(soup, exhibition_url)
            sanitized_name = self.sanitize_filename(exhibition_name)
            print(f"  Exhibition: {exhibition_name}")
            
            # Extract images
            image_urls = self.extract_images_from_page(exhibition_url, soup)
            print(f"  Found {len(image_urls)} images")
            
            if not image_urls:
                print(f"  No images found on this page")
                return 0
            
            # Download images
            downloaded_count = 0
            for idx, img_url in enumerate(image_urls, start=1):
                # Determine file extension from URL
                parsed = urlparse(img_url)
                path = parsed.path.lower()
                extension = '.jpg'  # default
                
                for ext in ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.svg', '.bmp', '.tiff']:
                    if path.endswith(ext):
                        extension = ext
                        break
                
                # If no extension found, try to get from content-type
                if extension == '.jpg':
                    try:
                        head_response = self.session.head(img_url, timeout=10, allow_redirects=True)
                        content_type = head_response.headers.get('content-type', '').lower()
                        if 'png' in content_type:
                            extension = '.png'
                        elif 'gif' in content_type:
                            extension = '.gif'
                        elif 'webp' in content_type:
                            extension = '.webp'
                    except:
                        pass
                
                filename = f"{sanitized_name}-{idx:03d}{extension}"
                
                print(f"  Downloading {idx}/{len(image_urls)}: {filename}")
                if self.download_image(img_url, filename):
                    downloaded_count += 1
                
                # Rate limiting
                time.sleep(self.delay)
            
            print(f"  Successfully downloaded {downloaded_count}/{len(image_urls)} images")
            return downloaded_count
            
        except requests.RequestException as e:
            print(f"  Error fetching exhibition page: {e}")
            return 0
        except Exception as e:
            print(f"  Unexpected error processing exhibition: {e}")
            return 0
    
    def run(self):
        """
        Main execution method: fetch all exhibitions and download images.
        """
        print("=" * 60)
        print("Poster House Image Downloader")
        print("=" * 60)
        
        # Get all exhibition links
        exhibition_links = self.get_exhibition_links()
        
        if not exhibition_links:
            print("No exhibition links found. Exiting.")
            return
        
        print(f"\nStarting download process for {len(exhibition_links)} exhibitions...")
        print(f"Images will be saved to: {self.output_dir.absolute()}")
        print(f"Delay between requests: {self.delay}s\n")
        
        total_downloaded = 0
        successful_exhibitions = 0
        
        for idx, exhibition_url in enumerate(exhibition_links, start=1):
            print(f"\n[{idx}/{len(exhibition_links)}] ", end="")
            downloaded = self.process_exhibition(exhibition_url)
            total_downloaded += downloaded
            if downloaded > 0:
                successful_exhibitions += 1
            
            # Rate limiting between exhibitions
            if idx < len(exhibition_links):
                time.sleep(self.delay)
        
        print("\n" + "=" * 60)
        print("Download Complete!")
        print(f"  Total exhibitions processed: {len(exhibition_links)}")
        print(f"  Successful exhibitions: {successful_exhibitions}")
        print(f"  Total images downloaded: {total_downloaded}")
        print(f"  Output directory: {self.output_dir.absolute()}")
        print("=" * 60)


def main():
    """Main entry point."""
    downloader = PosterDownloader(
        base_url="https://posterhouse.org/exhibition-archive/",
        output_dir="posters",
        delay=1.0  # 1 second delay between requests
    )
    downloader.run()


if __name__ == "__main__":
    main()

